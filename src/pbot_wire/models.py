"""Portable protocol primitives; no dependency on the poker engine."""

from enum import StrEnum

PROTOCOL_VERSION = 1
MAX_FRAME_BYTES = 1024 * 1024
MAX_SAFE_INTEGER = (1 << 53) - 1
MAX_DEPTH = 32
DEFAULT_METRIC_SLOTS = 4


class FaultCode(StrEnum):
    INVALID_FRAME = "invalid_frame"
    FRAME_TOO_LARGE = "frame_too_large"
    INVALID_JSON = "invalid_json"
    INVALID_MESSAGE = "invalid_message"
    UNSUPPORTED_VERSION = "unsupported_version"
    INVALID_SEQUENCE = "invalid_sequence"
    CORRELATION_MISMATCH = "correlation_mismatch"
    DUPLICATE_REQUEST = "duplicate_request"
    INVALID_ACTION = "invalid_action"
    STALE_STATE = "stale_state"
    SESSION_CLOSED = "session_closed"
    TRANSPORT_EOF = "transport_eof"
    BOT_CRASH = "bot_crash"
    TIMEOUT = "timeout"
    INTERNAL_ERROR = "internal_error"


class ProtocolError(ValueError):
    """Safe fault classification: never includes raw payloads/private values."""

    def __init__(self, code=FaultCode.INVALID_MESSAGE):
        self.code = FaultCode(code)
        super().__init__(self.code.value)
