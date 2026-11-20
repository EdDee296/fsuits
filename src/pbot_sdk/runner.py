"""Packaged entry point. First literal argument names the bot's callback module."""
from contextlib import redirect_stdout
from importlib import import_module
from runpy import run_path
import sys

from pbot_wire.framing import FrameDecoder, encode_frame
from pbot_wire.models import MAX_FRAME_BYTES
from pbot_wire.reply import reply_to


def run(module_name):
    wire = sys.stdout.buffer
    decoder = FrameDecoder()
    with redirect_stdout(sys.stderr):
        strategy = run_path(module_name) if module_name.endswith('.py') else vars(import_module(module_name))
        metric_ids = ()
        while line := sys.stdin.buffer.readline(MAX_FRAME_BYTES + 2):
            if not line.endswith(b'\n'):
                raise ValueError('unterminated request frame')
            request, = decoder.feed(line)
            kind = request['type']
            data = request['payload']
            response = {}
            if kind == 'action_request':
                action = strategy['decide'](data['observation'])
                response = {'kind': action} if isinstance(action, str) else action
            elif kind == 'metrics_request':
                response = {'values': strategy['metrics'](data['observation'], metric_ids)}
            else:
                if kind == 'initialize':
                    metric_ids = tuple(data['metric_ids'])
                callback = strategy.get(kind)
                if callback is not None:
                    callback(data)
            wire.write(encode_frame(reply_to(request, response)))
            wire.flush()
            if kind == 'close':
                return
        decoder.finish()


if __name__ == '__main__':
    run(sys.argv[1])

