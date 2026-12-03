"""Developer host tools for staging SDK source and packing a developer project."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import pbot_wire


# Released Step 10 bundle. Keep old v1 archives usable after upgrading the toolkit.
LEGACY_V1 = {
    'pbot_sdk/__init__.py': '9514c836bc4a70503db274930563f907adf5ac2fe242e7f87e99e1bbef64bacb',
    'pbot_sdk/runner.py': 'ea9ade7af7bf7b597ff4313224e987916c519d6ea4c4935dba1d43671735de66',
    'pbot_wire/__init__.py': 'b828bbe68e04be468f2491c2ef6e31c03b304984deeeec209de86ecb07f3bb2a',
    'pbot_wire/codec.py': '955bf314138c7c7b73bff9bff55a8e91fd448932c83580a9a27be2959c88a3e2',
    'pbot_wire/framing.py': 'b339318a17409ce7a0179a57ae217f7ef2c2d3153510523eebf0b5af633e67ec',
    'pbot_wire/models.py': 'f75ee529961d53b3879f252d29fedceced9a5c32151313671ee16714a495646c',
    'pbot_wire/reply.py': '4cef70833aead1217091a454c73c46928772c201e126a641ad885976fac182f9',
    'pbot_wire/schema.py': 'c109200bd02293019ae0f1e6828db87e90194d913dbfda8657d2b7188018b94f',
}


def sdk_sources():
    sdk = Path(__file__).parent
    protocol = Path(pbot_wire.__file__).parent
    sources = {
        'pbot_sdk': (sdk, ('__init__.py', 'runner.py')),
        'pbot_wire': (protocol, ('__init__.py', 'codec.py', 'framing.py', 'models.py',
                                 'schema.py', 'reply.py')),
    }
    for prefix, (root, names) in sources.items():
        for name in names:
            yield f'{prefix}/{name}', (root / name).read_text(encoding='utf-8').encode('utf-8')


def copy_sdk(project):
    for prefix in ('pbot_sdk', 'pbot_wire'):
        (project / prefix).mkdir()
    files = []
    for path, content in sdk_sources():
        (project / path).write_bytes(content)
        files.append(path)
    return files


def sdk_inventories(legacy=LEGACY_V1):
    current = {name: sha256(content).hexdigest() for name, content in sdk_sources()}
    return {'1': [legacy, current], '2': [current]}


def pack_sdk(project, output, *, linux_wheels=None, profile=None):
    """Wrap the declared Python adapter using a validated snapshot of the project."""
    from pbot_packages import build_package

    output = Path(output)
    if output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory(prefix='sdk-package-') as folder:
        root = Path(folder)
        snapshot = root / 'source.pbot'
        info = build_package(project, snapshot)
        doc = info.manifest.to_dict()
        if profile is not None:
            doc['runtime']['profile'] = profile
        entry = doc['entrypoint']
        if doc['runtime']['language'] != 'python' or not entry['path'].endswith('.py'):
            raise ValueError('Declare the Python adapter as the recipe entry point.')
        stage = root / 'project'
        stage.mkdir()
        files = {path: {'role': 'code'} for path in copy_sdk(stage)}
        with ZipFile(snapshot) as archive:
            for path, item in doc['files'].items():
                if path.split('/')[0].casefold() in ('pbot_sdk', 'pbot_wire', 'pbot_sdk.py', 'pbot_wire.py'):
                    raise ValueError(f'Choose a payload path outside the SDK namespaces: {path}')
                dest = stage / path
                dest.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(path) as source, dest.open('xb') as target:
                    shutil.copyfileobj(source, target)
                files[path] = {'role': item['role']}
        doc['files'] = files
        if linux_wheels is not None:
            from .linux_wheels import PROFILE, locked_wheels
            if doc['runtime']['profile'] != PROFILE:
                raise ValueError('Set the hosted Linux CPU profile before bundling Linux wheels.')
            lock_root = Path(linux_wheels)
            lock = json.loads((lock_root / 'lock.json').read_text(encoding='utf-8'))
            if any(item['role'] == 'dependency' for item in files.values()):
                raise ValueError('Put every runtime wheel in the Linux lock directory when using --linux-wheels.')
            for wheel in locked_wheels(lock_root, lock):
                path = f'wheels/{wheel.name}'
                target = stage / path
                target.parent.mkdir(exist_ok=True)
                with wheel.open('rb') as source, target.open('xb') as destination:
                    shutil.copyfileobj(source, destination)
                files[path] = {'role': 'dependency'}
            locked_wheels(stage / 'wheels', lock)
        doc['entrypoint'] = dict(path='pbot_sdk/runner.py', args=[entry['path'], *entry['args']])
        (stage / 'manifest.json').write_text(json.dumps(doc), encoding='utf-8')
        return build_package(stage, output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Pack an adapter and its explicitly declared payloads.')
    parser.add_argument('project', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--linux-wheels', type=Path)
    args = parser.parse_args()
    try:
        print(pack_sdk(args.project, args.output, linux_wheels=args.linux_wheels).content_id)
    except (ValueError, OSError) as error:
        parser.exit(1, f'Package failed: {error}\n')

