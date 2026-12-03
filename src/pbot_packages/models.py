"""Immutable static package values and configurable parser guardrails."""
from dataclasses import dataclass, fields
from enum import StrEnum
from hashlib import sha256
import json


class ErrorCode(StrEnum):
    INVALID_MANIFEST = 'invalid_manifest'
    INVALID_PATH = 'invalid_path'
    UNSUPPORTED_FORMAT = 'unsupported_format'
    INVALID_ARCHIVE = 'invalid_archive'
    INTEGRITY_MISMATCH = 'integrity_mismatch'
    LIMIT_EXCEEDED = 'limit_exceeded'
    INVALID_SOURCE = 'invalid_source'
    SOURCE_CHANGED = 'source_changed'


class PackageError(ValueError):
    def __init__(self, code=ErrorCode.INVALID_MANIFEST):
        self.code = ErrorCode(code)
        super().__init__(self.code.value)


def require(condition, code=ErrorCode.INVALID_MANIFEST):
    if not condition:
        raise PackageError(code)


@dataclass(frozen=True, slots=True)
class Limits:
    max_archive_bytes: int = 256 * 1024 * 1024
    max_expanded_bytes: int = 1024 * 1024 * 1024
    max_files: int = 10000
    max_manifest_bytes: int = 4 * 1024 * 1024
    max_central_directory_bytes: int = 8 * 1024 * 1024
    max_depth: int = 32
    chunk_bytes: int = 65536

    def __post_init__(self):
        require(all(type(getattr(self, f.name)) is int and getattr(self, f.name) > 0 for f in fields(self)))


@dataclass(frozen=True, slots=True)
class Manifest:
    _json: bytes

    def to_dict(self):
        return json.loads(self._json)

    def to_json(self):
        return self._json.decode('utf-8')

    @property
    def content_id(self):
        return sha256(self._json).hexdigest()


@dataclass(frozen=True, slots=True)
class Recipe:
    _json: bytes

    def to_dict(self):
        return json.loads(self._json)

    def to_json(self):
        return self._json.decode('utf-8')


@dataclass(frozen=True, slots=True)
class PackageInfo:
    manifest: Manifest
    archive_sha256: str
    archive_bytes: int
    expanded_bytes: int

    @property
    def content_id(self):
        return self.manifest.content_id

    def to_dict(self, *, include_manifest=False):
        data = self.manifest.to_dict()
        result = dict(validation_level='structure-and-integrity', execution_compatibility='not_checked',
                      content_id=self.content_id, archive_sha256=self.archive_sha256,
                      archive_bytes=self.archive_bytes, expanded_bytes=self.expanded_bytes,
                      payload_files=len(data['files']), runtime=data['runtime'], metrics=data['metrics'])
        if include_manifest:
            result['manifest'] = data
        return result
