"""Validate the standalone fsuits release inventory before publishing."""

import argparse
from email import message_from_bytes
from hashlib import sha256
import json
from pathlib import Path
import re
import stat
import tarfile
from zipfile import ZipFile

MODULES = {
    'fsuits': ['__init__.py'],
    'pbot_packages': ['__init__.py', '__main__.py', 'archive.py', 'builder.py', 'manifest.py', 'models.py'],
    'pbot_sdk': ['__init__.py', 'bundle.py', 'linux_wheels.py', 'runner.py'],
    'pbot_wire': ['__init__.py', 'codec.py', 'deadlines.py', 'framing.py', 'models.py', 'reply.py', 'schema.py'],
    'poker_toolkit': ['__init__.py', 'cli.py', 'compare.py', 'process.py', 'report.py', 'runtime.py',
                      'statistics.py', 'table.py', 'baselines/policies.py', 'baselines/strategy.py',
                      'example/manifest.json', 'example/price_reader.py'],
}
RUNTIME = {f'{module}/{file}' for module, files in MODULES.items() for file in files}
SOURCE = {'LICENSE', 'MANIFEST.in', 'PKG-INFO', 'README.md', 'pyproject.toml', 'setup.cfg',
          'examples/price_reader.py', 'examples/quickstart.py', 'tests/test_callbacks.py', 'tests/test_kit.py'}
EGG_INFO = {'PKG-INFO', 'SOURCES.txt', 'dependency_links.txt', 'entry_points.txt', 'requires.txt', 'top_level.txt'}
WHEEL_INFO = {'METADATA', 'RECORD', 'WHEEL', 'entry_points.txt', 'top_level.txt', 'licenses/LICENSE'}
PRIVATE_MARKERS = re.compile(
    rb'pbot_(?:engine|protocol|demo|sim|secure|records|backend|playtest)|'
    rb'github_pat_|gh[pousr]_[A-Za-z0-9]{20}|-----BEGIN [A-Z ]*PRIVATE KEY|'
    rb'[A-Z]:[\\/](?:Users|Projects)[\\/]|/var/tmp/|GOCSPX-[A-Za-z0-9_-]{15,}|'
    rb'127\.0\.0\.1|192\.168\.[0-9]+\.[0-9]+|postgres(?:ql)?://', re.I)
LICENSE_PLACEHOLDERS = re.compile(
    rb'[<>{}\[\]]|__[a-z][a-z0-9_]*__|'
    rb'\b(?:TBD|TBA|TODO|FIXME|placeholder|replace me|insert name here|copyright[ _-]+(?:holder|owner)|'
    rb'your[ _-]+(?:(?:full|legal|copyright)[ _-]+)*name|(?:full|legal|author|company)[ _-]+name)\b|'
    rb'^Copyright \(c\) (?:year|yyyy)\b|'
    rb'^Copyright \(c\) \d{4} (?:name|unknown|n/?a|x{3,})\s*$',
    re.IGNORECASE | re.MULTILINE,
)


def compare_approved(version, archives, approved):
    expected_archives = approved['archives']
    if version != approved['version'] or archives.keys() != expected_archives.keys():
        raise ValueError('Distribution version or archive filenames differ from the approved release.')
    differences = []
    for archive, files in archives.items():
        expected = expected_archives[archive]
        differences.extend(f'{archive}: missing {path}' for path in sorted(expected.keys() - files.keys()))
        differences.extend(f'{archive}: unexpected {path}' for path in sorted(files.keys() - expected.keys()))
        differences.extend(
            f'{archive}: changed {path}' for path in sorted(files.keys() & expected.keys())
            if sha256(files[path]).hexdigest() != expected[path]
        )
    if differences:
        raise ValueError('Files differ from the approved content:\n' + '\n'.join(differences))


def release_contents(directory, publish):
    wheels, sources = list(directory.glob('*.whl')), list(directory.glob('*.tar.gz'))
    if len(wheels) != 1 or len(sources) != 1 or set(directory.iterdir()) != set(wheels + sources):
        raise ValueError('Expected exactly one wheel and one source archive.')
    wheel, sdist = wheels[0], sources[0]
    match = re.fullmatch(r'fsuits-([A-Za-z0-9.!+_]+)-py3-none-any\.whl', wheel.name)
    if not match:
        raise ValueError('Unexpected wheel filename.')
    version = match[1]
    root = 'fsuits-' + version
    if sdist.name != root + '.tar.gz':
        raise ValueError('The wheel and source archive versions differ.')
    info = root + '.dist-info/'
    expected_wheel = RUNTIME | {info + path for path in WHEEL_INFO}
    expected_source = {root + '/' + path for path in SOURCE |
                       {'src/' + path for path in RUNTIME} |
                       {'src/fsuits.egg-info/' + path for path in EGG_INFO}}
    with ZipFile(wheel) as archive:
        files = archive.infolist()
        if (len(files) != len(expected_wheel) or set(archive.namelist()) != expected_wheel
                or any(stat.S_ISLNK(item.external_attr >> 16) for item in files)):
            raise ValueError('Wheel inventory differs from the approved file list.')
        wheel_data = {path: archive.read(path) for path in expected_wheel}
    with tarfile.open(sdist) as archive:
        files = [entry for entry in archive if not entry.isdir()]
        if (len(files) != len(expected_source) or {item.name for item in files} != expected_source
                or any(not item.isfile() for item in files)):
            raise ValueError('Source archive inventory differs from the approved file list.')
        source_data = {item.name: archive.extractfile(item).read() for item in files}
    for name, data in list(wheel_data.items()) + list(source_data.items()):
        if PRIVATE_MARKERS.search(data):
            raise ValueError(f'Private source or credential marker in {name}.')
    if any(wheel_data[path] != source_data[root + '/src/' + path] for path in RUNTIME):
        raise ValueError('Runtime files differ between the wheel and source archive.')
    license_text = wheel_data[info + 'licenses/LICENSE']
    if license_text != source_data[root + '/LICENSE']:
        raise ValueError('License files differ across distributions.')
    if LICENSE_PLACEHOLDERS.search(license_text):
        raise ValueError('LICENSE contains an unfilled placeholder.')
    if publish and not re.match(rb'MIT License\r?\n\r?\nCopyright \(c\) \d{4} [^\r\n]+\r?\n\r?\nPermission is hereby granted,',
                                license_text):
        raise ValueError('Publishing requires the MIT license text and copyright notice.')
    for raw_metadata in (wheel_data[info + 'METADATA'], source_data[root + '/PKG-INFO']):
        metadata = message_from_bytes(raw_metadata)
        if metadata['Name'] != 'fsuits' or metadata['Version'] != version:
            raise ValueError('Invalid distribution metadata.')
        if metadata.get_all('License-Expression') != ['MIT'] or metadata.get_all('License-File') != ['LICENSE']:
            raise ValueError('Distribution metadata must declare MIT and include LICENSE.')
    return version, {wheel: wheel_data, sdist: source_data}


def check_hosted_sdk(files, approved):
    # The packager normalizes these text files to LF before embedding them.
    actual = {path: sha256(data.replace(b'\r\n', b'\n')).hexdigest() for path, data in files.items()
              if path.startswith(('pbot_sdk/', 'pbot_wire/'))}
    changed = sorted(path for path in actual.keys() | approved.keys() if actual.get(path) != approved.get(path))
    if changed:
        raise ValueError('Hosted SDK approval inventory mismatch:\n' + '\n'.join(changed))


def check_hosted_sdk_tree(source, approved):
    files = {path.relative_to(source).as_posix(): path.read_bytes()
             for package in ('pbot_sdk', 'pbot_wire')
             for path in (source / package).rglob('*') if path.is_file()}
    check_hosted_sdk(files, approved)


def check_testpypi(version, sums, published):
    if published['info']['name'] != 'fsuits' or published['info']['version'] != version:
        raise ValueError('TestPyPI metadata refers to a different release.')
    urls = published['urls']
    observed = {record['filename']: record['digests']['sha256'] for record in urls if not record['yanked']}
    if len(urls) != len(sums) or observed != sums:
        raise ValueError('TestPyPI release files differ from the verified CI archives or are yanked.')


def inspect(directory, publish, approved=None, sdk_approval=None):
    version, contents = release_contents(directory, publish)
    if approved is not None:
        compare_approved(version, {artifact.name: files for artifact, files in contents.items()}, approved)
    if sdk_approval is not None:
        wheel_files = next(files for artifact, files in contents.items() if artifact.suffix == '.whl')
        check_hosted_sdk(wheel_files, sdk_approval)
    return version, *((artifact, set(files)) for artifact, files in contents.items())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--publish', action='store_true')
    parser.add_argument('--approved-content', type=Path, help='Compare every archive member to the reviewed SHA-256 inventory.')
    parser.add_argument('--sdk-approval', type=Path, help='Check SDK and wire sources against the hosted-release approval.')
    parser.add_argument('--sdk-source', type=Path, help='Also check every SDK and wire file under this src directory.')
    parser.add_argument('--sha256sums', type=Path, help='Write archive hashes for the publishing job after verification.')
    parser.add_argument('--testpypi-record', type=Path, help='Require matching published TestPyPI file hashes.')
    args = parser.parse_args()
    approved = json.loads(args.approved_content.read_text(encoding='utf-8')) if args.approved_content else None
    if args.approved_content and not isinstance(approved, dict):
        parser.error('--approved-content must be a JSON object.')
    sdk_approval = json.loads(args.sdk_approval.read_text(encoding='utf-8')) if args.sdk_approval else None
    if args.sdk_approval and not isinstance(sdk_approval, dict):
        parser.error('--sdk-approval must be a JSON object.')
    if args.sdk_source and sdk_approval is None:
        parser.error('--sdk-source requires --sdk-approval.')
    try:
        if args.sdk_source:
            check_hosted_sdk_tree(args.sdk_source, sdk_approval)
        version, *artifacts = inspect(args.directory, args.publish, approved, sdk_approval)
    except ValueError as error:
        parser.exit(1, f'{error}\n')
    sums = {}
    for artifact, names in artifacts:
        print(f'{artifact.name} ({len(names)} files)')
        digest = sha256(artifact.read_bytes()).hexdigest()
        print('SHA-256 ' + digest)
        sums[artifact.name] = digest
        print(*sorted(names), sep='\n')
    if args.testpypi_record:
        try:
            check_testpypi(version, sums, json.loads(args.testpypi_record.read_text(encoding='utf-8')))
        except ValueError as error:
            parser.exit(1, f'{error}\n')
    if args.sha256sums:
        args.sha256sums.write_text(''.join(f'{digest}  {name}\n' for name, digest in sums.items()),
                                   encoding='ascii', newline='\n')
    print('Approved inventory for fsuits ' + version)


if __name__ == '__main__':
    main()
