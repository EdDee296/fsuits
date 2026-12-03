"""Static local tools only: no run, unpack, install or network command."""
import argparse
from dataclasses import fields
import json

from . import Limits, PackageError, build_package, inspect_package, validate_package


def main(argv=None):
    parser = argparse.ArgumentParser(description='Build/inspect static .pbot packages; execution is not checked.')
    commands = parser.add_subparsers(dest='command', required=True)
    for command in ('pack', 'inspect', 'validate'):
        sub = commands.add_parser(command)
        sub.add_argument('path')
        if command == 'pack':
            sub.add_argument('--output', required=True)
            sub.add_argument('--overwrite', action='store_true')
        for field in fields(Limits):
            sub.add_argument('--'+field.name.replace('_', '-'), type=int, default=field.default)
    args = parser.parse_args(argv)
    try:
        limits = Limits(**{field.name: getattr(args, field.name) for field in fields(Limits)})
        if args.command == 'pack':
            result = build_package(args.path, args.output, overwrite=args.overwrite, limits=limits)
        else:
            result = (inspect_package if args.command == 'inspect' else validate_package)(args.path, limits=limits)
        print(json.dumps(result.to_dict(include_manifest=args.command == 'inspect'), sort_keys=True))
        return 0
    except (PackageError, OSError) as error:
        import sys
        code = error.code.value if isinstance(error, PackageError) else (
            'output_exists' if isinstance(error, FileExistsError) else 'io_error')
        print(json.dumps(dict(status='error', code=code)), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
