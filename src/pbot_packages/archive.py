"""Bounded, non-extracting ZIP reader for package v1.

Parse metadata before inflating. Unlike readers which stop at the advertised
uncompressed size, verify the entire DEFLATE stream and reject hidden output.
"""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import os
import stat
import struct
import zlib

from .manifest import parse_manifest, path_name, paths_unique
from .models import ErrorCode as E, Limits, PackageError, PackageInfo, require


def _read(stream, offset, count, end):
    require(0 <= offset <= end and 0 <= count <= end-offset, E.INVALID_ARCHIVE)
    stream.seek(offset)
    data = stream.read(count)
    require(len(data) == count, E.INVALID_ARCHIVE)
    return data


def _extra(raw, values):
    """Resolve only ZIP64 sentinel fields; other allowed extras are inert metadata."""
    found = {}
    while raw:
        require(len(raw) >= 4, E.INVALID_ARCHIVE)
        key, length = struct.unpack_from('<HH', raw)
        require(key not in found and length <= len(raw)-4, E.INVALID_ARCHIVE)
        require(key in (1, 0x5455, 0x000a, 0x7875), E.UNSUPPORTED_FORMAT)
        found[key], raw = raw[4:4+length], raw[4+length:]
    sizes = found.get(1, b'')
    resolved = []
    for value, maximum, width in values:
        if value == maximum:
            require(len(sizes) >= width, E.INVALID_ARCHIVE)
            value = int.from_bytes(sizes[:width], 'little')
            sizes = sizes[width:]
        resolved.append(value)
    require(not sizes, E.INVALID_ARCHIVE)
    return resolved


@dataclass
class _Entry:
    name: str
    raw_name: bytes
    needed: int
    flags: int
    method: int
    time: int
    date: int
    crc: int
    compressed: int
    size: int
    offset: int
    start: int = 0


def _directory(stream, end, limits):
    raw = _read(stream, end-22, 22, end)
    sig, disk, cd_disk, disk_count, count, size, offset, comment = struct.unpack('<4s4H2IH', raw)
    require(sig == b'PK\x05\x06' and disk == cd_disk == comment == 0, E.INVALID_ARCHIVE)
    boundary = end-22
    locator = _read(stream, boundary-20, 20, end) if boundary >= 20 else b''
    if locator[:4] == b'PK\x06\x07':
        _, which_disk, position, disks = struct.unpack('<4sIQI', locator)
        require(which_disk == 0 and disks == 1 and position+56 == boundary-20, E.INVALID_ARCHIVE)
        fields = struct.unpack('<4sQ2H2I4Q', _read(stream, position, 56, end))
        signature, record_size, made, needed, disk64, cd_disk64, dc64, c64, s64, o64 = fields
        require(signature == b'PK\x06\x06' and record_size == 44 and needed == 45
                and disk64 == cd_disk64 == 0 and dc64 == c64, E.INVALID_ARCHIVE)
        require(disk_count in (65535, c64) and count in (65535, c64)
                and size in (0xffffffff, s64) and offset in (0xffffffff, o64), E.INVALID_ARCHIVE)
        count, size, offset, boundary = c64, s64, o64, position
    else:
        require(disk_count == count and count != 65535 and size != 0xffffffff
                and offset != 0xffffffff, E.INVALID_ARCHIVE)
    require(1 <= count <= limits.max_files+1 and size <= limits.max_central_directory_bytes, E.LIMIT_EXCEEDED)
    require(offset+size == boundary, E.INVALID_ARCHIVE)
    data = _read(stream, offset, size, end)
    entries, cursor, expanded = [], 0, 0
    for _ in range(count):
        require(cursor+46 <= len(data), E.INVALID_ARCHIVE)
        fields = struct.unpack_from('<4s6H3I5H2I', data, cursor)
        (signature, made, needed, flags, method, time, date, crc, compressed, usize,
         nlen, xlen, clen, disk, internal, external, local) = fields
        require(signature == b'PK\x01\x02' and 10 <= needed <= 45, E.INVALID_ARCHIVE)
        require(needed >= (20 if method == 8 else 10), E.INVALID_ARCHIVE)
        require(method in (0, 8) and flags & ~(0x808 | (6 if method == 8 else 0)) == 0,
                E.UNSUPPORTED_FORMAT)
        require(made >> 8 in (0, 3) and clen == 0, E.UNSUPPORTED_FORMAT)
        require(cursor+46+nlen+xlen <= len(data), E.INVALID_ARCHIVE)
        name_bytes = data[cursor+46:cursor+46+nlen]
        try:
            name = name_bytes.decode('ascii')
        except UnicodeError:
            raise PackageError(E.INVALID_PATH) from None
        path_name(name, allow_manifest=True)
        mode = external >> 16
        require(stat.S_IFMT(mode) in (0, stat.S_IFREG) and external & 0xffff & ~0x27 == 0,
                E.INVALID_ARCHIVE)
        extra = data[cursor+46+nlen:cursor+46+nlen+xlen]
        require(needed >= 45 or (usize != 0xffffffff and compressed != 0xffffffff
                and local != 0xffffffff and disk != 65535), E.INVALID_ARCHIVE)
        usize, compressed, local, disk = _extra(extra, [(usize, 0xffffffff, 8),
                (compressed, 0xffffffff, 8), (local, 0xffffffff, 8), (disk, 65535, 4)])
        require(disk == 0 and local < offset, E.INVALID_ARCHIVE)
        require(usize <= limits.max_expanded_bytes, E.LIMIT_EXCEEDED)
        if name == 'manifest.json':
            require(usize <= limits.max_manifest_bytes, E.LIMIT_EXCEEDED)
        expanded += usize
        require(expanded <= limits.max_expanded_bytes, E.LIMIT_EXCEEDED)
        entries.append(_Entry(name, name_bytes, needed, flags, method, time, date, crc, compressed, usize, local))
        cursor += 46+nlen+xlen
    require(cursor == len(data), E.INVALID_ARCHIVE)
    paths_unique([entry.name for entry in entries])
    require(sum(entry.name == 'manifest.json' for entry in entries) == 1, E.INVALID_ARCHIVE)
    ordered = sorted(entries, key=lambda item: item.offset)
    require(ordered[0].offset == 0, E.INVALID_ARCHIVE)
    for index, entry in enumerate(ordered):
        boundary = ordered[index+1].offset if index+1 < len(ordered) else offset
        fields = struct.unpack('<4s5H3I2H', _read(stream, entry.offset, 30, boundary))
        signature, needed, flags, method, time, date, crc, cs, us, nl, xl = fields
        require(signature == b'PK\x03\x04' and (needed, flags, method, time, date) ==
                (entry.needed, entry.flags, entry.method, entry.time, entry.date), E.INVALID_ARCHIVE)
        require(_read(stream, entry.offset+30, nl, boundary) == entry.raw_name, E.INVALID_ARCHIVE)
        extra = _read(stream, entry.offset+30+nl, xl, boundary)
        zip64 = us == 0xffffffff or cs == 0xffffffff
        require(not zip64 or needed >= 45, E.INVALID_ARCHIVE)
        us, cs = _extra(extra, [(us, 0xffffffff, 8), (cs, 0xffffffff, 8)])
        entry.start = entry.offset+30+nl+xl
        data_end = entry.start+entry.compressed
        require(data_end <= boundary, E.INVALID_ARCHIVE)
        if flags & 8:
            require(crc in (0, entry.crc) and cs in (0, entry.compressed) and us in (0, entry.size),
                    E.INVALID_ARCHIVE)
            length = boundary-data_end
            base = 20 if zip64 else 12
            require(length in (base, base+4), E.INVALID_ARCHIVE)
            descriptor = _read(stream, data_end, length, boundary)
            if length == base+4:
                require(descriptor[:4] == b'PK\x07\x08', E.INVALID_ARCHIVE)
                descriptor = descriptor[4:]
            values = struct.unpack('<IQQ' if zip64 else '<III', descriptor)
            require(values == (entry.crc, entry.compressed, entry.size), E.INVALID_ARCHIVE)
        else:
            require((crc, cs, us) == (entry.crc, entry.compressed, entry.size)
                    and data_end == boundary, E.INVALID_ARCHIVE)
    return entries, expanded


def _inflate(stream, entry, limits, *, capture=False):
    digest, crc, count, captured = sha256(), 0, 0, bytearray()
    decoder = zlib.decompressobj(-15) if entry.method == 8 else None
    stream.seek(entry.start)
    left = entry.compressed
    def consume(data):
        nonlocal crc, count
        count += len(data)
        require(count <= entry.size, E.INTEGRITY_MISMATCH)
        digest.update(data)
        crc = zlib.crc32(data, crc)
        if capture:
            captured.extend(data)
    while left:
        data = stream.read(min(left, limits.chunk_bytes))
        require(bool(data), E.INVALID_ARCHIVE)
        left -= len(data)
        if decoder is None:
            consume(data)
        else:
            while data:
                old = len(data)
                result = decoder.decompress(data, min(limits.chunk_bytes, entry.size-count+1))
                data = decoder.unconsumed_tail
                consume(result)
                require(not decoder.unused_data and (not data or len(data) < old or result), E.INVALID_ARCHIVE)
    if decoder is not None:
        # Drain bounded pending output; never use unbounded flush().
        while True:
            result = decoder.decompress(b'', min(limits.chunk_bytes, entry.size-count+1))
            consume(result)
            if not result:
                break
        require(decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail, E.INVALID_ARCHIVE)
    require(count == entry.size and crc == entry.crc, E.INTEGRITY_MISMATCH)
    return digest.hexdigest(), bytes(captured) if capture else None


def _stamp(value):
    # Windows fstat/stat expose different ctime semantics on some filesystems.
    return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns


def inspect_package(path, *, limits=Limits()):
    """Validate actual archive bytes without extraction, imports or execution."""
    require(type(limits) is Limits)
    path = Path(path)
    require(stat.S_ISREG(path.stat().st_mode), E.INVALID_SOURCE)
    try:
        with path.open('rb') as stream:
            before = stream_stat = os.fstat(stream.fileno())
            require(stat.S_ISREG(stream_stat.st_mode), E.INVALID_SOURCE)
            end = stream_stat.st_size
            require(end <= limits.max_archive_bytes, E.LIMIT_EXCEEDED)
            entries, expanded = _directory(stream, end, limits)
            root = next(e for e in entries if e.name == 'manifest.json')
            _, document = _inflate(stream, root, limits, capture=True)
            manifest = parse_manifest(document, limits=limits)
            inventory = manifest.to_dict()['files']
            require(set(inventory) == {e.name for e in entries if e is not root}, E.INTEGRITY_MISMATCH)
            for entry in entries:
                if entry is not root:
                    require(inventory[entry.name]['size'] == entry.size, E.INTEGRITY_MISMATCH)
                    digest, _ = _inflate(stream, entry, limits)
                    require(inventory[entry.name]['sha256'] == digest, E.INTEGRITY_MISMATCH)
            digest = sha256()
            stream.seek(0)
            remaining = end
            while remaining:
                data = stream.read(min(remaining, limits.chunk_bytes))
                require(bool(data), E.SOURCE_CHANGED)
                remaining -= len(data)
                digest.update(data)
            require(_stamp(before) == _stamp(os.fstat(stream.fileno()))
                    == _stamp(path.stat()), E.SOURCE_CHANGED)
        return PackageInfo(manifest, digest.hexdigest(), end, expanded)
    except (struct.error, zlib.error, OverflowError):
        raise PackageError(E.INVALID_ARCHIVE) from None


def validate_package(path, *, limits=Limits()):
    """Same full static checks as inspect; no claim of runtime compatibility."""
    return inspect_package(path, limits=limits)
