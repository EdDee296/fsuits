"""Prepare verified, trusted local Python packages without a package index."""

from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from hashlib import sha256
from importlib.util import find_spec
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
import time
import zipfile

from pbot_packages import Limits, PackageError, inspect_package
from pbot_packages.manifest import path_name, paths_unique


PROFILE = 'local.cpython-3.14-win-amd64-cpu-v1'
MAX_WHEELS = 128
MAX_METADATA = 1024 * 1024


class RuntimeErrorReport(ValueError):
    """Owner-facing check failure with a stable stage/code and a proposed fix."""

    def __init__(self, stage, code, detail, fix):
        super().__init__(detail)
        self.stage = stage
        self.code = code
        self.detail = detail
        self.fix = fix

    def to_dict(self):
        return dict(status='failed', code=self.code, detail=self.detail, fix=self.fix)


@dataclass(frozen=True, slots=True)
class PackageBot:
    path: Path
    strategy_seed: int | None = None
    expected_content_id: str | None = None
    expected_archive_sha256: str | None = None

    def __post_init__(self):
        object.__setattr__(self, 'path', Path(self.path))
        for value in (self.expected_content_id, self.expected_archive_sha256):
            if value is not None and (not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value)):
                raise ValueError('expected a lower-case SHA-256 hex digest')
        if self.strategy_seed is not None and (
            type(self.strategy_seed) is not int or not -(1 << 63) <= self.strategy_seed < (1 << 63)
        ):
            raise ValueError('strategy seed must be a signed 64-bit integer')


@dataclass(frozen=True, slots=True)
class CapturedBot:
    path: Path
    spec: PackageBot
    manifest: dict
    content_id: str
    archive_sha256: str

    def identity(self):
        return dict(content_id=self.content_id, archive_sha256=self.archive_sha256,
                    runtime=self.manifest['runtime'].copy(), strategy_seed=self.spec.strategy_seed)


@dataclass(frozen=True, slots=True)
class Launch:
    command: tuple
    cwd: Path
    env: dict
    installer_version: str | None
    preparation_seconds: float


def interpreter():
    if (sys.implementation.name != 'cpython' or sys.version_info[:2] != (3, 14)
            or sys.platform != 'win32' or platform.machine().lower() not in ('amd64', 'x86_64')
            or sys.maxsize <= 2**32 or getattr(sys, '_is_gil_enabled', lambda: True)() is False
            or 't' in getattr(sys, 'abiflags', '')):
        raise RuntimeErrorReport('profile', 'unsupported_host',
                                 f'{PROFILE} requires standard 64-bit Windows CPython 3.14.',
                                 'Run using the supported local Python interpreter.')
    return Path(getattr(sys, '_base_executable', sys.executable)).resolve()


def _copy(source, destination, limit, chunk_bytes):
    count = 0
    digest = sha256()
    with destination.open('xb') as output:
        while chunk := source.read(chunk_bytes):
            count += len(chunk)
            if count > limit:
                raise RuntimeErrorReport('preparation', 'size_limit',
                                         'Package data exceeds the local preparation limit.',
                                         'Reduce the package payload or raise the local runtime limit.')
            digest.update(chunk)
            output.write(chunk)
    return count, digest.hexdigest()


def capture(spec: PackageBot, destination: Path, limits: Limits):
    interpreter()
    try:
        if not spec.path.is_file():
            raise OSError('not a regular file')
        with spec.path.open('rb') as source:
            _, digest = _copy(source, destination, limits.max_archive_bytes, limits.chunk_bytes)
        info = inspect_package(destination, limits=limits)
    except PackageError as error:
        raise RuntimeErrorReport('package', error.code.value, f'Package validation failed: {error.code.value}.',
                                 'Rebuild the .pbot from its complete verified payload.') from error
    except OSError as error:
        raise RuntimeErrorReport('package', 'file_error', 'Could not read or stage the package file.',
                                 'Check the package path and available temporary storage.') from error

    if (digest != info.archive_sha256
            or spec.expected_content_id not in (None, info.content_id)
            or spec.expected_archive_sha256 not in (None, info.archive_sha256)):
        raise RuntimeErrorReport('package', 'identity_mismatch', 'Captured package hash differs from the expected hash.',
                                 'Select the intended package or verify and update the expected identity.')
    manifest = info.manifest.to_dict()
    if manifest['runtime'] != {'language': 'python', 'profile': PROFILE}:
        raise RuntimeErrorReport('profile', 'unsupported_profile',
                                 f'This runner accepts the Python profile {PROFILE}.',
                                 'Use the documented runtime profile and supply wheels built for it.')
    entry = manifest['entrypoint']['path']
    if not entry.endswith('.py'):
        raise RuntimeErrorReport('profile', 'invalid_entrypoint', 'The Python entrypoint must be a .py code file.',
                                 'Set entrypoint.path to the packaged Python adapter script.')
    return CapturedBot(destination, spec, manifest, info.content_id, info.archive_sha256)


def _stage_payload(bot, payload, limits):
    payload.mkdir()
    with zipfile.ZipFile(bot.path) as archive:
        for name, file in bot.manifest['files'].items():
            destination = payload / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(name) as source:
                count, digest = _copy(source, destination, file['size'], limits.chunk_bytes)
            if (count, digest) != (file['size'], file['sha256']):
                raise RuntimeErrorReport('preparation', 'integrity_mismatch',
                                         f'Staged file {name} did not match its inventory.',
                                         'Rebuild the package and retry.')


def _wheel_size(wheel, limits):
    """Bound nested metadata and rule out requirements that name remote files."""
    try:
        with zipfile.ZipFile(wheel) as archive:
            files = archive.infolist()
            names = []
            expanded = 0
            for item in files:
                name = item.orig_filename
                path_name(name.rstrip('/') if item.is_dir() else name)
                mode = item.external_attr >> 16
                if stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR) or item.flag_bits & 1:
                    raise ValueError('links, special files and encrypted entries are unsupported')
                if not item.is_dir():
                    names.append(name)
                expanded += item.file_size
            paths_unique(names)
            if expanded > limits.max_expanded_bytes or len(files) > limits.max_files:
                raise ValueError('expanded wheel is over the local limits')
            metadata = [name for name in names if re.fullmatch(r'[^/]+\.dist-info/METADATA', name)]
            if len(metadata) != 1 or archive.getinfo(metadata[0]).file_size > MAX_METADATA:
                raise ValueError('expected one bounded distribution METADATA file')
            message = BytesParser(policy=policy.default).parsebytes(archive.read(metadata[0]))
            if message.defects or not message.get('Name') or not message.get('Version'):
                raise ValueError('invalid wheel metadata')
            if any('@' in req for req in message.get_all('Requires-Dist', [])):
                raise ValueError('direct URL dependencies are outside the offline profile')
            # Core metadata headers end at the first empty line. pip gets the
            # same local wheel as the inspector, with no supplied requirements file.
            return expanded, len(files)
    except (ValueError, OSError, zipfile.BadZipFile, RuntimeError, KeyError) as error:
        raise RuntimeErrorReport('dependencies', 'invalid_wheel',
                                 f'{wheel.name}: {error}',
                                 'Bundle an intact compatible wheel with ordinary versioned dependencies.') from error


def _base_env(scratch):
    allowed = {'PATH', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE'}
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    env.update(TEMP=str(scratch), TMP=str(scratch))
    return env


_PIP = """
import runpy, sys
location = sys.argv.pop(1)
sys.path.append(location)
runpy.run_module('pip', run_name='__main__')
"""


def _dependencies(bot, payload, libs, scratch, root, limits, timeout, *, python=None):
    wheels = {name: file for name, file in bot.manifest['files'].items()
              if file['role'] == 'dependency' and name.endswith('.whl')}
    libs.mkdir()
    if not wheels:
        return None
    if len(wheels) > MAX_WHEELS:
        raise RuntimeErrorReport('dependencies', 'wheel_limit', 'Too many bundled wheels.',
                                 'Bundle only the libraries the bot needs to run.')
    total, entries = 0, 0
    for name in wheels:
        expanded, count = _wheel_size(payload / name, limits)
        total += expanded
        entries += count
        if total > limits.max_expanded_bytes or entries > limits.max_files:
            raise RuntimeErrorReport('dependencies', 'wheel_limit', 'Combined wheels exceed local preparation limits.',
                                     'Reduce dependencies or raise the local runtime limits.')
    if shutil.disk_usage(root).free < total * 2:
        raise RuntimeErrorReport('dependencies', 'disk_space', 'Insufficient temporary space for wheel preparation.',
                                 'Free temporary disk space or reduce dependencies.')

    pip = find_spec('pip')
    if pip is None or pip.origin is None:
        raise RuntimeErrorReport('dependencies', 'installer_missing', 'The host Python environment does not have pip.',
                                 'Install pip into the trusted host environment and try again.')
    location = str(Path(pip.origin).resolve().parents[1])
    requirements = root / 'verified-wheels.txt'
    requirements.write_text(
        ''.join(f"{(payload / name).as_uri()} --hash=sha256:{file['sha256']}\n"
                for name, file in wheels.items()), encoding='utf-8')
    env = _base_env(scratch)
    env['PIP_CONFIG_FILE'] = os.devnull
    installer = [str(interpreter() if python is None else python), '-I', '-S', '-B', '-X', 'utf8', '-c', _PIP, location,
                 '--isolated', '--disable-pip-version-check', '--no-cache-dir']
    kwargs = dict(cwd=root, env=env, timeout=timeout,
                  creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    try:
        version = subprocess.run([*installer, '--version'], capture_output=True, check=True, **kwargs)
        with (root / 'install.log').open('w+b') as log:
            completed = subprocess.run(
                [*installer, 'install', '--no-index', '--only-binary=:all:', '--require-hashes',
                 '--ignore-installed', '--no-compile', '--no-input', '--progress-bar', 'off',
                 '--target', str(libs), '--requirement', str(requirements)],
                stdout=log, stderr=subprocess.STDOUT, **kwargs)
            if completed.returncode:
                log.seek(max(0, log.tell() - 4000))
                detail = log.read().decode('utf-8', 'replace').strip()
                raise RuntimeErrorReport('dependencies', 'install_failed', detail or 'Wheel preparation failed.',
                                         'Bundle a compatible wheel for every required package and resolve version conflicts.')
        installed_bytes = sum(path.stat().st_size for path in libs.rglob('*') if path.is_file())
        if installed_bytes > limits.max_expanded_bytes:
            raise RuntimeErrorReport('dependencies', 'wheel_limit', 'Installed dependencies exceed the local limit.',
                                     'Reduce dependencies or raise the local runtime limit.')
    except subprocess.TimeoutExpired as error:
        raise RuntimeErrorReport('dependencies', 'install_timeout', 'Wheel preparation exceeded its time limit.',
                                 'Reduce dependency size or increase the local preparation timeout.') from error
    except subprocess.CalledProcessError as error:
        raise RuntimeErrorReport('dependencies', 'installer_failed', 'Could not start the trusted pip installer.',
                                 'Check pip in the local host environment.') from error
    return version.stdout.decode('utf-8', 'replace').split()[1]


_BOOT = """
import runpy, sys
payload, libs, entry = sys.argv[1:4]
sys.argv[:] = [entry, *sys.argv[4:]]
sys.path.extend((payload, libs))
runpy.run_path(entry, run_name='__main__')
"""


def prepare(bot, root: Path, limits: Limits, timeout: float):
    started = time.perf_counter()
    try:
        root.mkdir()
        payload, libs, scratch = (root / name for name in ('payload', 'dependencies', 'work'))
        scratch.mkdir()
        _stage_payload(bot, payload, limits)
        version = _dependencies(bot, payload, libs, scratch, root, limits, timeout)
        entry = bot.manifest['entrypoint']
        env = _base_env(scratch)
        env['PBOT_WORK_DIR'] = str(scratch)
        if bot.spec.strategy_seed is not None:
            env['PBOT_STRATEGY_SEED'] = str(bot.spec.strategy_seed)
        command = (str(interpreter()), '-I', '-S', '-B', '-u', '-X', 'utf8', '-c', _BOOT,
                   str(payload), str(libs), str(payload / entry['path']), *entry['args'])
        return Launch(command, payload, env, version, time.perf_counter() - started)
    except (OSError, zipfile.BadZipFile) as error:
        raise RuntimeErrorReport('preparation', 'workspace_error', 'Could not prepare the verified package workspace.',
                                 'Check temporary disk space and rebuild the package if needed.') from error
