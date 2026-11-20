"""Bounded strict JSON codec. Standalone Python 3.11+, standard library only."""

import json

from .models import FaultCode, MAX_FRAME_BYTES, MAX_SAFE_INTEGER, ProtocolError
from .schema import validate_message


def _object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ProtocolError(FaultCode.INVALID_JSON)
        value[key] = item
    return value


def _integer(text):
    if len(text.lstrip("-")) > 16:
        raise ProtocolError()
    value = int(text)
    if abs(value) > MAX_SAFE_INTEGER:
        raise ProtocolError()
    return value


def _constant(_):
    raise ProtocolError(FaultCode.INVALID_JSON)


def encode_message(message: dict) -> bytes:
    validate_message(message)
    try:
        payload = json.dumps(message, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise ProtocolError(FaultCode.INVALID_JSON) from None
    if len(payload) > MAX_FRAME_BYTES:
        raise ProtocolError(FaultCode.FRAME_TOO_LARGE)
    return payload


def decode_message(payload: bytes) -> dict:
    if type(payload) is not bytes:
        raise ProtocolError(FaultCode.INVALID_FRAME)
    if len(payload) > MAX_FRAME_BYTES:
        raise ProtocolError(FaultCode.FRAME_TOO_LARGE)
    if not payload or b"\r" in payload or b"\n" in payload:
        raise ProtocolError(FaultCode.INVALID_FRAME)
    try:
        message = json.loads(payload.decode("utf-8"), object_pairs_hook=_object,
                             parse_int=_integer, parse_constant=_constant)
    except ProtocolError:
        raise
    except (ValueError, UnicodeError, RecursionError):
        raise ProtocolError(FaultCode.INVALID_JSON) from None
    validate_message(message)
    return message
