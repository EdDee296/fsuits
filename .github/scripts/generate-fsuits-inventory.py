"""Build a committed toolkit tree and make a candidate approval inventory."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
from zipfile import ZipFile


def generate(repo, ref, output, sdk_approval):
    git = ['git', '-C', str(repo)]
    commit = subprocess.check_output(
        [*git, 'rev-parse', '--verify', '--end-of-options', ref + '^{commit}'], text=True
    ).strip()
    checker = run_path(str(Path(__file__).with_name('check-fsuits-release.py')))
    approved_sdk = json.loads(sdk_approval.read_text(encoding='utf-8'))
    output.mkdir(parents=True)
    artifacts = output / 'artifacts'
    with TemporaryDirectory(dir=output) as temporary:
        work = Path(temporary)
        snapshot = work / 'source.zip'
        subprocess.run([*git, '-c', 'core.autocrlf=true', 'archive', '--format=zip', f'--output={snapshot}', commit],
                       check=True)
        source = work / 'source'
        with ZipFile(snapshot) as archive:
            archive.extractall(source)
        project = tomllib.loads((source / 'pyproject.toml').read_text(encoding='utf-8'))['project']
        if project['name'] != 'fsuits':
            raise ValueError('Select a standalone fsuits toolkit commit.')
        checker['check_hosted_sdk_tree'](source / 'src', approved_sdk)
        subprocess.run([sys.executable, '-m', 'build', '--no-isolation', '--outdir', str(artifacts), str(source)], check=True)
    version, contents = checker['release_contents'](artifacts, True)
    if version != project['version']:
        raise ValueError('Built version differs from pyproject.toml.')
    wheel_files = next(files for artifact, files in contents.items() if artifact.suffix == '.whl')
    checker['check_hosted_sdk'](wheel_files, approved_sdk)
    return {
        'source_commit': commit,
        'version': version,
        'reference_sha256': {artifact.name: sha256(artifact.read_bytes()).hexdigest() for artifact in contents},
        'archives': {artifact.name: {path: sha256(files[path]).hexdigest() for path in sorted(files)}
                     for artifact, files in contents.items()},
    }


def logical_files(inventory):
    root = f"fsuits-{inventory['version']}"
    indexed = {}
    for archive, files in inventory['archives'].items():
        kind = 'wheel' if archive.endswith('.whl') else 'sdist'
        for path, digest in files.items():
            logical_path = path.removeprefix(root + '/').replace(root + '.dist-info/', '.dist-info/', 1)
            indexed[kind, logical_path] = digest
    return indexed


def write_diff(before, after, output):
    old, new = logical_files(before), logical_files(after)
    lines = [f"Inventory diff {before['version']} -> {after['version']}"]
    lines.extend(f'- {kind} {path} {old[kind, path]}' for kind, path in sorted(old.keys() - new.keys()))
    lines.extend(f'+ {kind} {path} {new[kind, path]}' for kind, path in sorted(new.keys() - old.keys()))
    for kind, path in sorted(old.keys() & new.keys()):
        if old[kind, path] != new[kind, path]:
            lines.append(f'~ {kind} {path}\n  {old[kind, path]} -> {new[kind, path]}')
    output.write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, default=Path.cwd(), help='Standalone fsuits checkout.')
    parser.add_argument('--commit', required=True)
    parser.add_argument('--output', type=Path, required=True, help='New directory for the archives and draft inventory.')
    parser.add_argument('--sdk-approval', type=Path, required=True)
    parser.add_argument('--previous', type=Path, help='Previous approved inventory to compare.')
    args = parser.parse_args()
    output = args.output.resolve()
    inventory = generate(args.repo.resolve(), args.commit, output, args.sdk_approval)
    draft = output / f"fsuits-{inventory['version']}-approved.json"
    draft.write_text(json.dumps(inventory, indent=2) + '\n', encoding='utf-8', newline='\n')
    if args.previous:
        previous = json.loads(args.previous.read_text(encoding='utf-8'))
        write_diff(previous, inventory, output / 'inventory-diff.txt')
    print(f'Draft inventory for review: {draft}')


if __name__ == '__main__':
    main()
