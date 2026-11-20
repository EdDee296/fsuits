"""Match replies to the corresponding v1 request."""
from .codec import decode_message, encode_message
from .schema import REQUESTS, require

RESPONSE_TYPES = dict(initialize="ready", hand_start="ack", action_request="action",
                       metrics_request="metrics", hand_end="ack", close="ack")
CORRELATION = ("protocol_version", "request_id", "session_id", "match_id", "segment_id", "hand_id")


def reply_to(request, payload=None):
    """Construct a detached reference reply; does not imply session acceptance."""
    source = decode_message(encode_message(request))
    require(source["type"] in REQUESTS)
    response = {key: source[key] for key in CORRELATION}
    response.update(type=RESPONSE_TYPES[source["type"]], payload={} if payload is None else payload)
    return decode_message(encode_message(response))
