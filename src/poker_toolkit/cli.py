"""Create and package poker bots for 4suits."""

import argparse
import ast
from importlib.resources import files
from pathlib import Path
import sys
from zipfile import BadZipFile, ZipFile

from packaging.utils import parse_wheel_filename
from pbot_packages import Limits
from pbot_packages.manifest import parse_recipe
from pbot_sdk.bundle import pack_sdk
from pbot_sdk.linux_wheels import PROFILE, TAGS


def write_example(target):
    target.mkdir()
    for resource in files('poker_toolkit').joinpath('example').iterdir():
        if resource.is_file() and resource.name.endswith(('.py', '.json')):
            (target / resource.name).write_bytes(resource.read_bytes())


def package_project(project, output, lock):
    if lock is None:
        limits = Limits()
        with (project / 'manifest.json').open('rb') as handle:
            recipe = parse_recipe(handle.read(limits.max_manifest_bytes + 1), limits=limits).to_dict()
        for name, item in recipe['files'].items():
            if item['role'] == 'dependency' and not parse_wheel_filename(Path(name).name)[3].intersection(TAGS):
                raise ValueError(f'Choose a compatible Linux CPU wheel for {name}.')
    return pack_sdk(project, output, linux_wheels=lock, profile=PROFILE)


def top_level_names(module):
    names = set()
    for statement in module.body:
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(statement.name)
        elif isinstance(statement, (ast.Import, ast.ImportFrom)):
            names.update(alias.asname or alias.name.split('.', 1)[0] for alias in statement.names)
        elif isinstance(statement, ast.Assign):
            for target in statement.targets:
                names.update(node.id for node in ast.walk(target)
                             if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store))
        elif isinstance(statement, ast.AnnAssign) and statement.value is not None:
            if isinstance(statement.target, ast.Name):
                names.add(statement.target.id)
    return names


def warn_about_callbacks(output, info):
    adapter = info.manifest.to_dict()['entrypoint']['args'][0]
    try:
        # Read the adapter from the packaged snapshot so the warning describes these exact bytes.
        with ZipFile(output) as archive:
            module = ast.parse(archive.read(adapter), filename=adapter)
    except (OSError, BadZipFile, KeyError, SyntaxError, ValueError, RecursionError) as error:
        print(f'warning: could not inspect top-level callbacks in {adapter}: {error}', file=sys.stderr)
        return

    names = top_level_names(module)
    missing = [name for name in ('decide', 'metrics') if name not in names]
    if missing:
        print(f"warning: {adapter} has no top-level callback named {', '.join(missing)}", file=sys.stderr)


def main(argv=None):
    parser = argparse.ArgumentParser(prog='fsuits', description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('example', help='create a starter project').add_argument('directory', type=Path)
    package = commands.add_parser('package', help='build the upload package')
    package.add_argument('project', type=Path)
    package.add_argument('-o', '--output', type=Path, required=True)
    package.add_argument('--linux-wheels', type=Path)
    args = parser.parse_args(argv)

    try:
        if args.command == 'example':
            write_example(args.directory)
        else:
            info = package_project(args.project, args.output, args.linux_wheels)
            warn_about_callbacks(args.output, info)
            print(f'Packaged {args.output} for {PROFILE}. Content ID: {info.content_id}')
    except (OSError, ValueError) as error:
        print(f'{args.command}: {error}', file=sys.stderr)
        return 1
    return 0
