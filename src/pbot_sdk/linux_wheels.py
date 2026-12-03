"""Developer tooling for locking and fetching wheels for the hosted Linux CPU profile."""

import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from packaging.requirements import Requirement
from packaging.tags import compatible_tags, cpython_tags
from packaging.utils import parse_wheel_filename


PROFILE = 'secure.cpython-3.14-linux-amd64-cpu-v1'
PLATFORMS = (
    *(f'manylinux_2_{minor}_x86_64' for minor in range(36, 4, -1)),
    'manylinux2014_x86_64', 'manylinux2010_x86_64', 'manylinux1_x86_64', 'linux_x86_64',
)
TAGS = frozenset((*cpython_tags((3, 14), ('cp314',), PLATFORMS),
                   *compatible_tags((3, 14), 'cp314', PLATFORMS)))
PYPI = 'https://pypi.org/simple'
PIN = re.compile(r'([a-z0-9][a-z0-9._-]*)==([^ ;\\]+)((?:\s+--hash=sha256:[a-f0-9]{64})+)', re.I)


def digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def inventory(root, resolver):
    entries = []
    for wheel in sorted(root.glob('*.whl')):
        name, version, _, tags = parse_wheel_filename(wheel.name)
        if not tags.intersection(TAGS):
            raise ValueError(f'Wheel is incompatible with the hosted Linux profile: {wheel.name}')
        entries.append(dict(name=name, version=str(version), file=wheel.name, sha256=digest(wheel)))
    if len({entry['name'] for entry in entries}) != len(entries):
        raise ValueError('Use exactly one wheel for each distribution.')
    return dict(format=1, profile=PROFILE, resolver=resolver, wheels=entries)


def locked_wheels(root, lock=None):
    if lock is None:
        lock = json.loads((root / 'lock.json').read_text(encoding='utf-8'))
    if lock.get('format') != 1 or lock.get('profile') != PROFILE or not isinstance(lock.get('resolver'), str):
        raise ValueError('This lock is for a different runtime profile.')
    found = inventory(root, lock['resolver'])
    if found != lock:
        raise ValueError('Wheel names, versions, or hashes differ from the lock. Restore the locked wheel directory.')
    return [root / item['file'] for item in found['wheels']]


def read_requirements(path):
    roots = []
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        line = line.split('#', 1)[0].strip()
        if not line:
            continue
        requirement = Requirement(line)
        if requirement.url:
            raise ValueError('Use named package requirements instead of URLs or local paths.')
        roots.append(str(requirement))
    if not roots:
        raise ValueError('List at least one dependency to fetch.')
    return roots


def verify_pins(path):
    contents = re.sub(r'(?m)^\s*#.*$', '', path.read_text(encoding='utf-8'))
    contents = contents.replace('\\\n', ' ')
    if not all(PIN.fullmatch(line.strip()) for line in contents.splitlines() if line.strip()):
        raise ValueError('The resolver produced a requirement without exact versions and SHA-256 hashes.')


def resolve(requirements, output, *, uv='uv', find_links=None):
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError('The lock directory already exists. Reuse it or choose a fresh directory to refresh.')
    output.parent.mkdir(parents=True, exist_ok=True)
    roots = read_requirements(Path(requirements))
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('UV_', 'PIP_'))}
    env['PIP_CONFIG_FILE'] = os.devnull
    resolver = subprocess.check_output([uv, '--version'], text=True, env=env, timeout=15).strip()
    with TemporaryDirectory(dir=output.parent) as temporary:
        tmp = Path(temporary)
        result = tmp / 'result'
        result.mkdir()
        roots_file = result / 'requirements.in'
        roots_file.write_text('\n'.join(roots) + '\n', encoding='utf-8', newline='\n')
        pins = tmp / 'requirements.txt'
        index_args = ['--index-url', PYPI] if find_links is None else ['--no-index', '--find-links', str(find_links)]
        subprocess.run([uv, '--no-config', '--cache-dir', str(tmp / 'uv-cache'), 'pip', 'compile', str(roots_file),
                        '--python', sys.executable, '--python-version', '3.14.0', '--python-platform',
                        'x86_64-manylinux_2_36', '--only-binary', ':all:', '--generate-hashes',
                        '--no-header', '--no-annotate', '--output-file', str(pins), *index_args],
                       env=env, check=True, timeout=300)
        verify_pins(pins)
        platform_args = [arg for platform in PLATFORMS for arg in ('--platform', platform)]
        subprocess.run([sys.executable, '-m', 'pip', '--isolated', '--disable-pip-version-check', 'download',
                        '--only-binary=:all:', '--no-deps', '--require-hashes', '--implementation', 'cp',
                        '--python-version', '3.14.0', '--abi', 'cp314', '--dest', str(result),
                        '--requirement', str(pins), *platform_args, *index_args],
                       env=env, check=True, timeout=300)
        lock = inventory(result, resolver)
        if not lock['wheels']:
            raise ValueError('No wheels matched the hosted Linux environment.')
        (result / 'lock.json').write_text(json.dumps(lock, indent=2) + '\n', encoding='utf-8')
        result.rename(output)
    return lock


def lock_existing(wheel_directory, output):
    """Record exact versions and bytes for wheels fetched with another trusted tool."""
    source = Path(wheel_directory).resolve(strict=True)
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError('Choose an unused output directory.')
    lock = inventory(source, 'existing wheel directory')
    if not lock['wheels']:
        raise ValueError('No compatible wheels found in the supplied directory.')
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as directory:
        stage = Path(directory) / 'result'
        stage.mkdir()
        for entry in lock['wheels']:
            filename = entry['file']
            shutil.copyfile(source / filename, stage / filename)
        locked_wheels(stage, lock)
        (stage / 'lock.json').write_text(json.dumps(lock, indent=2) + '\n', encoding='utf-8')
        stage.rename(output)
    return lock


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('requirements', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--uv', default='uv')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--find-links', type=Path)
    mode.add_argument('--existing', action='store_true', help='lock the wheels in the input directory')
    args = parser.parse_args()
    try:
        if args.existing:
            lock = lock_existing(args.requirements, args.output)
        else:
            lock = resolve(args.requirements, args.output, uv=args.uv, find_links=args.find_links)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f'Linux wheel fetch failed: {error}\n')
    print(f'Locked {len(lock["wheels"])} wheels in {args.output}.')


if __name__ == '__main__':
    main()
