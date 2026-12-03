"""Explicit-file, deterministic, offline package builder. Never run payloads."""
from hashlib import sha256
import os
from pathlib import Path
import stat
import tempfile
import zipfile

from .archive import _stamp, inspect_package
from .manifest import parse_manifest, parse_recipe
from .models import ErrorCode as E, Limits, require


def _is_link(path, metadata):
    return stat.S_ISLNK(metadata.st_mode) or bool(getattr(metadata, 'st_file_attributes', 0) & 0x400)


def _checked(path, *, directory=False):
    metadata = path.lstat()
    require(not _is_link(path, metadata), E.INVALID_SOURCE)
    require(stat.S_ISDIR(metadata.st_mode) if directory else stat.S_ISREG(metadata.st_mode), E.INVALID_SOURCE)
    return metadata


def _source(root, name):
    path = root
    parts = name.split('/')
    for part in parts[:-1]:
        path = path/part
        _checked(path, directory=True)
    path = path/parts[-1]
    return path, _checked(path)


class _LimitedWriter:
    def __init__(self, stream, maximum):
        self.stream, self.maximum = stream, maximum

    def write(self, data):
        require(self.stream.tell()+len(data) <= self.maximum, E.LIMIT_EXCEEDED)
        return self.stream.write(data)

    def tell(self):
        return self.stream.tell()

    def seek(self, *args):
        return self.stream.seek(*args)

    def flush(self):
        return self.stream.flush()


def _zip_info(name, size):
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.create_system = 3
    info.external_attr = 0o100644 << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    info.compress_level = 6
    info.file_size = size
    return info


def _copy_file(path, output, limits, remaining):
    digest, count = sha256(), 0
    with path.open('rb') as source:
        require(stat.S_ISREG(os.fstat(source.fileno()).st_mode), E.INVALID_SOURCE)
        while True:
            data = source.read(min(limits.chunk_bytes, remaining-count+1))
            if not data:
                break
            count += len(data)
            require(count <= remaining, E.LIMIT_EXCEEDED)
            digest.update(data)
            output.write(data)
    return count, digest.hexdigest()


def build_package(project_root, output, *, overwrite=False, limits=Limits()):
    """Pack only recipe-listed regular files, verify, then atomically install.

    Local single-writer tool, not a hardened concurrent build service. Ordinary
    source mutations fail closed; every successful inventory describes bytes
    independently checked from the completed archive.
    """
    require(type(limits) is Limits and type(overwrite) is bool)
    root, destination = Path(project_root).absolute(), Path(output).absolute()
    for parent in (*reversed(root.parents), root):
        _checked(parent, directory=True)
    recipe_path, recipe_stamp = _source(root, 'manifest.json')
    require(recipe_stamp.st_size <= limits.max_manifest_bytes, E.LIMIT_EXCEEDED)
    with recipe_path.open('rb') as source:
        recipe = parse_recipe(source.read(limits.max_manifest_bytes+1), limits=limits)
    document = recipe.to_dict()
    sources = {name: _source(root, name) for name in sorted(document['files'])}
    require(destination.resolve() not in {p.resolve() for p, _ in sources.values()} | {recipe_path.resolve()},
            E.INVALID_SOURCE)
    if os.path.lexists(destination) and not overwrite:
        raise FileExistsError('output_exists')
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix='.pbot-', suffix='.tmp', dir=destination.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, 'w+b') as stream:
            writer = _LimitedWriter(stream, limits.max_archive_bytes)
            with zipfile.ZipFile(writer, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6,
                                 allowZip64=True) as archive:
                total = 0
                for name, (path, before) in sources.items():
                    require(before.st_size <= limits.max_expanded_bytes-total, E.LIMIT_EXCEEDED)
                    with archive.open(_zip_info(name, before.st_size), 'w') as member:
                        count, digest = _copy_file(path, member, limits, limits.max_expanded_bytes-total)
                    document['files'][name].update(size=count, sha256=digest)
                    total += count
                final = parse_manifest(document, limits=limits)
                encoded = final.to_json().encode('utf-8')
                archive.writestr(_zip_info('manifest.json', len(encoded)), encoded)
            stream.flush()
            os.fsync(stream.fileno())
        for name, (path, before) in sources.items():
            current_path, after = _source(root, name)
            require(current_path == path and _stamp(before) == _stamp(after), E.SOURCE_CHANGED)
        require(_stamp(recipe_stamp) == _stamp(_checked(recipe_path)), E.SOURCE_CHANGED)
        result = inspect_package(temporary, limits=limits)
        require(result.manifest == final, E.INTEGRITY_MISMATCH)
        if os.path.lexists(destination) and not overwrite:
            raise FileExistsError('output_exists')
        os.replace(temporary, destination)
        return result
    finally:
        temporary.unlink(missing_ok=True)
