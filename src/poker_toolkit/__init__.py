"""Tools for testing and packaging trusted poker bots locally."""

import sys


def main():
    # Check the platform and interpreter before importing simulator dependencies.
    if (sys.argv[1:2] in (['check'], ['compare']) and
            (sys.platform != 'win32' or sys.implementation.name != 'cpython'
             or sys.version_info[:2] != (3, 14))):
        print('Local check and simulation require Windows x64 with standard CPython 3.14.', file=sys.stderr)
        return 1

    from .cli import main as run

    return run()
