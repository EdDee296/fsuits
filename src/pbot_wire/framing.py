"""Bounded incremental UTF-8 JSON-lines framing, independent of any process."""

from .codec import decode_message, encode_message
from .models import FaultCode, MAX_FRAME_BYTES, ProtocolError


def encode_frame(message: dict) -> bytes:
    return encode_message(message) + b"\n"


class FrameDecoder:
    def __init__(self):
        self._buffer = bytearray()
        self._closed = False

    def feed(self, chunk: bytes) -> list[dict]:
        if self._closed:
            raise ProtocolError(FaultCode.SESSION_CLOSED)
        try:
            if type(chunk) is not bytes:
                raise ProtocolError(FaultCode.INVALID_FRAME)
            result = []
            offset = 0
            while offset < len(chunk):
                end = chunk.find(b"\n", offset)
                stop = len(chunk) if end == -1 else end
                size = len(self._buffer) + stop - offset
                last = chunk[stop-1] if stop > offset else (self._buffer[-1] if self._buffer else None)
                if size > MAX_FRAME_BYTES + (last == 13):
                    raise ProtocolError(FaultCode.FRAME_TOO_LARGE)
                self._buffer.extend(memoryview(chunk)[offset:stop])
                if end == -1:
                    break
                payload = bytes(self._buffer)
                self._buffer.clear()
                if payload.endswith(b"\r"):
                    payload = payload[:-1]
                result.append(decode_message(payload))
                offset = end+1
            return result
        except ProtocolError:
            self._closed = True
            self._buffer.clear()
            raise

    def finish(self):
        if self._closed:
            raise ProtocolError(FaultCode.SESSION_CLOSED)
        self._closed = True
        incomplete = bool(self._buffer)
        self._buffer.clear()
        if incomplete:
            raise ProtocolError(FaultCode.TRANSPORT_EOF)
