"""Bounded pipes for trusted local fixtures. This is not a sandbox."""

from collections import deque
import os
from pathlib import Path
from queue import Empty, Full, Queue
import subprocess
import sys
import threading
import time

from pbot_wire.framing import FrameDecoder, encode_frame
from pbot_wire.models import FaultCode, ProtocolError


class BotProcess:
    """One synchronous caller; pipe workers never touch engine/session state."""

    def __init__(self, command, *, shutdown_timeout=2.0, cwd=None, env=None, stderr_limit=None):
        self.shutdown_timeout = shutdown_timeout
        self._stderr_limit = stderr_limit
        command = list(command)
        if cwd is None and env is None:
            cwd = Path(__file__).resolve().parents[2]
            allowed = {'PATH', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'TEMP', 'TMP'}
            env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
            env.update(PYTHONPATH=str(cwd / 'src'), PYTHONIOENCODING='utf-8',
                       PYTHONUNBUFFERED='1', PYTHONDONTWRITEBYTECODE='1')
            if Path(command[0]).resolve() == Path(sys.executable).resolve():
                # Own the actual interpreter, not the Windows venv launcher.
                command[0] = getattr(sys, '_base_executable', sys.executable)
        elif cwd is None or env is None:
            raise ValueError('an explicit launch requires both cwd and env')
        self._process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            bufsize=0, shell=False, close_fds=True, cwd=cwd, env=env,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self._cv = threading.Condition()
        self._chunks = deque()
        self._error = None
        self._stdout_issue = False
        self._eof = False
        self._expecting = False
        self._stop = threading.Event()
        self._writes = Queue(maxsize=1)
        self._decoder = FrameDecoder()
        self._tail = bytearray()
        self._stderr_bytes = 0
        self.sent_bytes = 0
        self.received_bytes = 0
        self._closed = False
        self._threads = [threading.Thread(target=target, daemon=True,
                                          name=f'fixture-{self.pid}-{name}')
                         for target, name in ((self._read_stdout, 'stdout'),
                                              (self._read_stderr, 'stderr'),
                                              (self._write_stdin, 'stdin'))]
        try:
            for thread in self._threads:
                thread.start()
        except BaseException:
            self.close()
            raise

    @property
    def pid(self):
        return self._process.pid

    @property
    def returncode(self):
        return self._process.poll()

    @property
    def stderr_tail(self):
        with self._cv:
            return bytes(self._tail)

    @property
    def stderr_bytes(self):
        with self._cv:
            return self._stderr_bytes

    @property
    def stdout_issue(self):
        """Only a classification hint. Never retain unexpected stdout for reporting."""
        with self._cv:
            return self._stdout_issue

    @property
    def cleaned_up(self):
        return (self._closed and self.returncode is not None
                and not any(t.is_alive() for t in self._threads))

    def _set_error(self, code):
        with self._cv:
            if self._error is None:
                self._error = code
            self._cv.notify_all()

    def _read_stdout(self):
        try:
            while not self._stop.is_set():
                chunk = self._process.stdout.read(4096)
                with self._cv:
                    if not chunk:
                        self._eof = True
                        self._cv.notify_all()
                        return
                    self.received_bytes += len(chunk)
                    while len(self._chunks) >= 8 and not self._stop.is_set():
                        self._cv.wait(.05)  # Bounded backpressure, no dropped bytes.
                    if self._stop.is_set():
                        return
                    if not self._expecting:
                        self._stdout_issue = True
                        self._set_error(FaultCode.INVALID_SEQUENCE)
                        return
                    self._chunks.append(chunk)
                    self._cv.notify_all()
        except (OSError, ValueError):
            if not self._stop.is_set():
                self._set_error(FaultCode.TRANSPORT_EOF)

    def _read_stderr(self):
        try:
            while not self._stop.is_set():
                chunk = self._process.stderr.read(4096)
                if not chunk:
                    return
                with self._cv:
                    self._stderr_bytes += len(chunk)
                    if self._stderr_limit is not None and self._stderr_bytes > self._stderr_limit:
                        self._set_error(FaultCode.FRAME_TOO_LARGE)
                        return
                    self._tail.extend(chunk)
                    del self._tail[:-65536]
        except (OSError, ValueError):
            pass  # Diagnostics cannot turn into a protocol message.

    def _write_stdin(self):
        while not self._stop.is_set():
            try:
                frame, done = self._writes.get(timeout=.05)
            except Empty:
                continue
            try:
                view = memoryview(frame)
                while view and not self._stop.is_set():
                    written = self._process.stdin.write(view)
                    if not written:
                        raise BrokenPipeError()
                    self.sent_bytes += written
                    view = view[written:]
                self._process.stdin.flush()
            except (OSError, ValueError):
                if not self._stop.is_set():
                    self._set_error(self._exit_fault())
            finally:
                done.set()
                with self._cv:
                    self._cv.notify_all()

    def _exit_fault(self):
        # EOF can precede exit-code visibility by a scheduling instant.
        try:
            code = self._process.wait(timeout=.05)
        except subprocess.TimeoutExpired:
            code = None
        return FaultCode.BOT_CRASH if code not in (None, 0) else FaultCode.TRANSPORT_EOF

    def _check(self):
        if self._closed:
            raise ProtocolError(FaultCode.SESSION_CLOSED)
        if self._error is not None:
            raise ProtocolError(self._error)

    def check_idle(self):
        with self._cv:
            self._check()
            if self._chunks:
                self._stdout_issue = True
                self._set_error(FaultCode.INVALID_SEQUENCE)
                raise ProtocolError(FaultCode.INVALID_SEQUENCE)

    def exchange(self, request, *, timeout):
        deadline = time.monotonic() + timeout
        try:
            frame = encode_frame(request)
            with self._cv:
                self.check_idle()
                if self._expecting:
                    raise ProtocolError(FaultCode.INVALID_SEQUENCE)
                if self._eof:
                    raise ProtocolError(self._exit_fault())
                self._expecting = True
            done = threading.Event()
            try:
                self._writes.put_nowait((frame, done))
            except Full:
                raise ProtocolError(FaultCode.INVALID_SEQUENCE) from None
            with self._cv:
                while True:
                    self._check()
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise ProtocolError(FaultCode.TIMEOUT)
                    if not done.is_set():
                        self._cv.wait(min(remaining, .05))
                        continue
                    if self._chunks:
                        chunk = self._chunks.popleft()
                        self._cv.notify_all()
                        # Reject any bytes after a reply delimiter before handing
                        # even the first reply to the engine. No frame pipelining.
                        end = chunk.find(b'\n')
                        if end >= 0 and end != len(chunk) - 1:
                            self._stdout_issue = True
                            raise ProtocolError(FaultCode.INVALID_SEQUENCE)
                        try:
                            messages = self._decoder.feed(chunk)
                        except ProtocolError as error:
                            if error.code in (FaultCode.INVALID_JSON, FaultCode.INVALID_FRAME):
                                self._stdout_issue = True
                            raise
                        if messages:
                            if time.monotonic() >= deadline:
                                raise ProtocolError(FaultCode.TIMEOUT)
                            if len(messages) != 1 or self._chunks:
                                self._stdout_issue = True
                                raise ProtocolError(FaultCode.INVALID_SEQUENCE)
                            self._expecting = False
                            return messages[0]
                    elif self._eof:
                        self._decoder.finish()
                        raise ProtocolError(self._exit_fault())
                    else:
                        self._cv.wait(remaining)
        except ProtocolError as error:
            self._set_error(error.code)
            raise
        finally:
            with self._cv:
                self._expecting = False

    def close(self, *, graceful=False, before_terminate=None):
        if self._closed:
            return
        try:
            if graceful:
                try:
                    self._process.wait(timeout=self.shutdown_timeout)
                    if self._process.returncode != 0:
                        self._set_error(FaultCode.BOT_CRASH)
                except subprocess.TimeoutExpired:
                    self._set_error(FaultCode.TIMEOUT)
            if self._process.poll() is None:
                if before_terminate is not None:
                    before_terminate()
            if self._process.poll() is None:
                self._process.terminate()
                try:
                    self._process.wait(timeout=self.shutdown_timeout)
                except subprocess.TimeoutExpired:
                    self._process.kill()
                    self._process.wait(timeout=self.shutdown_timeout)
        finally:
            # Drain final private diagnostics to EOF after the child exits.
            for thread in self._threads[:2]:
                if thread.ident is not None:
                    thread.join(timeout=self.shutdown_timeout)
            self._stop.set()
            # Raw unbuffered pipes: after child exit, blocked I/O is released.
            for stream in (self._process.stdin, self._process.stdout, self._process.stderr):
                stream.close()
            for thread in self._threads:
                if thread.ident is not None:
                    thread.join(timeout=self.shutdown_timeout)
            self._closed = True

    @property
    def fault(self):
        return self._error
