"""Developer entry point for checking, comparing and packaging poker bots."""

import argparse
from contextlib import ExitStack
from importlib.resources import files
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from packaging.utils import parse_wheel_filename
from pbot_packages import inspect_package
from pbot_packages.manifest import parse_recipe
from pbot_sdk.bundle import pack_sdk, sdk_inventories
from pbot_sdk.linux_wheels import PROFILE as HOSTED, TAGS

from .compare import check, paired
from .report import write_report
from .runtime import PROFILE as LOCAL, RuntimeErrorReport, interpreter


STYLES = ('always-call', 'tight', 'pressure', 'pot-odds')
METRICS = ('call_chips', 'pot_odds_pct', 'pot_bb', 'stack_bb')


def write_resources(name, target):
    target.mkdir()
    for resource in files('poker_toolkit').joinpath(name).iterdir():
        if resource.is_file() and resource.name.endswith(('.py', '.json')):
            (target / resource.name).write_bytes(resource.read_bytes())


def project_manifest(project):
    with (project / 'manifest.json').open('rb') as handle:
        return parse_recipe(handle.read(4 * 1024**2 + 1)).to_dict()


def package_project(project, output, profile, lock):
    if profile == HOSTED and lock is None:
        for name, item in project_manifest(project)['files'].items():
            if item['role'] == 'dependency' and not parse_wheel_filename(Path(name).name)[3].intersection(TAGS):
                raise ValueError(f'Choose a compatible Linux CPU wheel for {name}.')
    return pack_sdk(project, output, linux_wheels=lock, profile=profile)


def local_package(source, output):
    if source.is_dir():
        return output, package_project(source, output, LOCAL, None)
    info = inspect_sdk_package(source)
    if info.manifest.to_dict()['runtime']['profile'] != LOCAL:
        raise ValueError('For local execution, use the source project or build a package with --target local.')
    return source, info


def inspect_sdk_package(path):
    info = inspect_package(path)
    manifest = info.manifest.to_dict()
    actual = {name: item['sha256'] for name, item in manifest['files'].items()
              if name.split('/', 1)[0].casefold() in ('pbot_sdk', 'pbot_wire', 'pbot_sdk.py', 'pbot_wire.py')}
    if (manifest['entrypoint']['path'] != 'pbot_sdk/runner.py'
            or actual not in sdk_inventories()[str(manifest['compatibility']['protocol_version'])]):
        raise ValueError('Rebuild with package to include the official SDK and its entry point.')
    return info


def baseline(style, project, output):
    write_resources('baselines', project)
    manifest = dict(format='pbot-package', format_version=1, bot_version='1.0.1',
                    runtime={'language': 'python', 'profile': LOCAL}, entrypoint={'path': 'strategy.py', 'args': [style]},
                    compatibility={'protocol_version': 1, 'rules_profile': 'heads-up-nlhe-100bb-v1'},
                    modes=['actions', 'metrics'],
                    metrics=[dict(id=key, label=key, description=key) for key in METRICS],
                    dependencies={'policy': 'offline', 'descriptors': []},
                    files={name: {'role': 'code'} for name in ('strategy.py', 'policies.py')})
    (project / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    pack_sdk(project, output)


def main(argv=None):
    parser = argparse.ArgumentParser(prog='fsuits', description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('example', help='create a starter project').add_argument('directory', type=Path)
    check_parser = commands.add_parser('check', help='check both SDK roles locally')
    check_parser.add_argument('source', type=Path)
    check_parser.add_argument('--report', type=Path)
    compare = commands.add_parser('compare', help='play official baselines or earlier packages')
    compare.add_argument('source', type=Path)
    compare.add_argument('--baseline', choices=STYLES, action='append')
    compare.add_argument('--previous', type=Path, action='append', default=[])
    compare.add_argument('--pairs', type=int, default=5, help='duplicate deal pairs per block')
    compare.add_argument('--blocks', type=int, default=1)
    compare.add_argument('--seed', type=int, default=42)
    compare.add_argument('--report', type=Path)
    package = commands.add_parser('package', help='build the upload package')
    package.add_argument('project', type=Path)
    package.add_argument('-o', '--output', type=Path, required=True)
    package.add_argument('--target', choices=('hosted', 'local'), default='hosted')
    package.add_argument('--linux-wheels', type=Path)
    args = parser.parse_args(argv)
    if args.command == 'compare' and min(args.pairs, args.blocks) <= 0:
        parser.error('Pairs and blocks must be positive.')

    try:
        if args.command == 'example':
            write_resources('example', args.directory)
            return 0
        if args.command == 'package':
            profile = HOSTED if args.target == 'hosted' else LOCAL
            info = package_project(args.project, args.output, profile, args.linux_wheels)
            print(f'Packaged {args.output} for {profile}. Content ID: {info.content_id}')
            return 0
        interpreter()
        if args.command == 'check' and args.source.is_file():
            info = inspect_sdk_package(args.source)
            if info.manifest.to_dict()['runtime']['profile'] == HOSTED:
                print('Hosted package integrity passed. To execute locally, check the source project. Upload validation still applies.')
                return 0
        with ExitStack() as stack:
            root = Path(stack.enter_context(TemporaryDirectory(prefix='fsuits-')))
            path, info = local_package(args.source, root / 'candidate.pbot')
            if args.command == 'check':
                ids = [metric['id'] for metric in info.manifest.to_dict()['metrics']]
                if len(ids) < 4:
                    raise ValueError('Declare at least four selectable metrics in manifest.json.')
                selections = [tuple(ids[:4])]
                if len(ids) > 4:
                    selections.append(tuple(ids[-4:]))
                metrics = check(path, selections)
                if args.report is not None:
                    write_report(dict(format=2, candidate_sha256=info.archive_sha256, decision_metrics=metrics), args.report)
                print(f'PASS: autonomous actions and {len(selections)} four-metric selection(s).')
                return 0
            opponents = []
            for index, style in enumerate(args.baseline or STYLES):
                other = root / f'baseline-{index}.pbot'
                baseline(style, root / f'baseline-{index}', other)
                opponents.append((style, other, inspect_package(other)))
            for index, source in enumerate(args.previous, start=1):
                other, identity = local_package(source, root / f'previous-{index}.pbot')
                opponents.append((f'previous-{index}', other, identity))
            rows = []
            for name, other, identity in opponents:
                row = paired(path, other, args.blocks, args.pairs, args.seed)
                row.update(opponent=name, archive_sha256=identity.archive_sha256)
                rows.append(row)
                print(f"{name}: {row['played_hands']} hands, {row['net_chips']:+d} chips, {row['bb_per_100']:+.2f} BB/100")
                if (interval := row['uncertainty']['interval']) is not None:
                    print(f'  Approximate 95% interval: {interval[0]:+.2f} to {interval[1]:+.2f} BB/100')
            if args.report is not None:
                write_report(dict(format=2 if any('decision_metrics' in row for row in rows) else 1,
                                  seed=args.seed, pairs=args.pairs, blocks=args.blocks,
                                  candidate_sha256=info.archive_sha256, opponents=rows), args.report)
            print('These are local head-to-head samples. Short runs verify integration and give noisy strength estimates.')
        return 0
    except RuntimeErrorReport as error:
        print(f'{error.stage}: {error.detail} {error.fix}', file=sys.stderr)
    except (OSError, ValueError) as error:
        print(f'{args.command}: {error}', file=sys.stderr)
    return 1
