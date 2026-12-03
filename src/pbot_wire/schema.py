"""Strict version-1 schemas and cross-field validation using JSON primitives."""

from dataclasses import dataclass
import json
import math
import re

from .models import DEFAULT_METRIC_SLOTS, FaultCode, MAX_DEPTH, MAX_FRAME_BYTES, MAX_SAFE_INTEGER, ProtocolError

REQUESTS = frozenset(("initialize", "hand_start", "action_request", "metrics_request", "hand_end", "close"))
REPLIES = frozenset(("ready", "ack", "action", "metrics"))
ACTIONS = frozenset(("fold", "check", "call", "bet", "raise", "all_in", "show", "muck"))
EVENTS = frozenset(("hand_started", "blind_posted", "hole_dealt", "board_dealt", "action",
                    "wagers_collected", "uncalled_refund", "runout_selected", "reveal",
                    "hand_resolved", "pot_distributed", "pot_awarded", "disclosure", "hand_ended"))
STREETS = frozenset(("preflop", "flop", "turn", "river"))
CARDS = frozenset(r+s for r in "23456789TJQKA" for s in "cdhs")
_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}\Z", re.ASCII)


def require(condition, code=FaultCode.INVALID_MESSAGE):
    if not condition:
        raise ProtocolError(code)


def shape(value, required, optional=()):
    require(type(value) is dict)
    require(set(required) <= value.keys() and value.keys() <= set(required) | set(optional))
    return value


def integer(value, minimum=0):
    require(type(value) is int and -MAX_SAFE_INTEGER <= value <= MAX_SAFE_INTEGER
            and (minimum is None or value >= minimum))
    return value


def identifier(value):
    require(type(value) is str and _ID.fullmatch(value) is not None)
    return value


def seat(value, nullable=False):
    if nullable and value is None:
        return value
    require(type(value) is int and value in (0, 1))
    return value


def choice(value, options):
    require(type(value) is str and value in options)
    return value


def pair(value, minimum=0):
    require(type(value) is list and len(value) == 2)
    for item in value:
        integer(item, minimum)
    return value


def cards(value):
    require(type(value) is list)
    require(all(type(c) is str and c in CARDS for c in value))
    require(len(value) == len(set(value)))
    return value


def json_values(value, depth=0):
    require(depth <= MAX_DEPTH)
    kind = type(value)
    if kind in (type(None), bool):
        return
    if kind is int:
        integer(value, None)
    elif kind is float:
        require(math.isfinite(value))
    elif kind is str:
        require(not any(0xD800 <= ord(c) <= 0xDFFF for c in value))
    elif kind is list:
        for item in value:
            json_values(item, depth+1)
    elif kind is dict:
        for key, item in value.items():
            require(type(key) is str)
            json_values(key, depth+1)
            json_values(item, depth+1)
    else:
        raise ProtocolError()


def validate_action(value):
    shape(value, ("kind",), ("amount",))
    kind = choice(value["kind"], ACTIONS)
    if kind in ("bet", "raise"):
        require("amount" in value)
        integer(value["amount"], 1)
    else:
        require("amount" not in value)


def metric_values(values):
    require(type(values) is dict)
    for key, number in values.items():
        identifier(key)
        require(type(number) in (int, float) and math.isfinite(number))
        if type(number) is int:
            integer(number, None)


@dataclass(frozen=True, slots=True)
class MetricLimits:
    max_bytes: int = 4096
    max_values: int = 32

    def __post_init__(self):
        require(1024 <= integer(self.max_bytes) <= MAX_FRAME_BYTES)
        require(DEFAULT_METRIC_SLOTS <= integer(self.max_values))

    @classmethod
    def from_environment(cls):
        import os
        defaults = cls()
        return cls(int(os.environ.get('PBOT_LIVE_METRIC_MAX_BYTES', defaults.max_bytes)),
                   int(os.environ.get('PBOT_LIVE_METRIC_MAX_VALUES', defaults.max_values)))

    def as_dict(self):
        return {'max_bytes': self.max_bytes, 'max_values': self.max_values}

    def check(self, values):
        require(type(values) is dict and len(values) <= self.max_values)
        metric_values(values)
        size = len(json.dumps(values, separators=(',', ':'), allow_nan=False).encode('utf-8'))
        require(size <= self.max_bytes)
        return size


def validate_decision_metrics(values, limits, *, catalog=None, selected=()):
    limits.check(values)
    require(set(selected) <= values.keys() and (catalog is None or values.keys() <= catalog))


def metric_session_options(manifest):
    return dict(protocol_version=manifest.get('compatibility', {}).get('protocol_version', 1),
                metric_catalog=[metric['id'] for metric in manifest.get('metrics', ())],
                metric_limits=MetricLimits.from_environment())


def balances(value, total):
    shape(value, ("stacks", "bets", "pot"))
    pair(value["stacks"])
    pair(value["bets"])
    integer(value["pot"])
    require(sum(value["stacks"]) + value["pot"] == total)
    require(sum(value["bets"]) <= value["pot"])


def validate_observation(value):
    shape(value, ("viewer", "button", "small_blind", "big_blind", "starting_stacks",
                  "stacks", "bets", "pot", "community_cards", "hole_cards", "actor",
                  "phase", "street", "legal_actions", "events"))
    viewer = seat(value["viewer"])
    seat(value["button"])
    integer(value["small_blind"], 1)
    integer(value["big_blind"], 1)
    require(value["big_blind"] == 2 * value["small_blind"])
    pair(value["starting_stacks"], 1)
    require(value["starting_stacks"] == [100 * value["big_blind"]] * 2)
    total = sum(value["starting_stacks"])
    integer(total)
    balances({key: value[key] for key in ("stacks", "bets", "pot")}, total)
    cards(value["community_cards"])
    require(len(value["community_cards"]) in (0, 3, 4, 5))
    holes = value["hole_cards"]
    require(type(holes) is list and len(holes) == 2)
    known = list(value["community_cards"])
    for i, hole in enumerate(holes):
        if hole is None:
            require(i != viewer)
        else:
            cards(hole)
            require(len(hole) == 2)
            known.extend(hole)
    require(len(set(known)) == len(known))
    actor = seat(value["actor"], True)
    phase = choice(value["phase"], ("betting", "awaiting_show_muck", "complete"))
    require((actor is None) == (phase == "complete"))
    choice(value["street"], STREETS)
    require(type(value["legal_actions"]) is list)
    legal_kinds = []
    for item in value["legal_actions"]:
        shape(item, ("kind", "min_amount", "max_amount"))
        kind = choice(item["kind"], ACTIONS)
        legal_kinds.append(kind)
        if kind in ("bet", "raise", "all_in"):
            integer(item["min_amount"], 1)
            integer(item["max_amount"], item["min_amount"])
            if kind == "all_in":
                require(item["min_amount"] == item["max_amount"])
        else:
            require(item["min_amount"] is None and item["max_amount"] is None)
    require(len(set(legal_kinds)) == len(legal_kinds))
    require(bool(legal_kinds) == (actor == viewer))
    if phase == "awaiting_show_muck" and actor == viewer:
        require(set(legal_kinds) == {"show", "muck"})
    elif phase == "betting":
        require(not ({"show", "muck"} & set(legal_kinds)))
    require(type(value["events"]) is list)
    previous_index = -1
    revealed = {}
    for event in value["events"]:
        shape(event, ("index", "kind", "street", "player", "amount", "cards", "action",
                      "before", "after", "refunds"))
        integer(event["index"])
        require(event["index"] > previous_index)
        previous_index = event["index"]
        kind = choice(event["kind"], EVENTS)
        player = seat(event["player"], True)
        if event["street"] is not None:
            choice(event["street"], STREETS)
        if event["amount"] is not None:
            integer(event["amount"])
        pair(event["refunds"])
        balances(event["before"], total)
        balances(event["after"], total)
        if event["action"] is not None:
            validate_action(event["action"])
        cards(event["cards"])
        if kind == "hole_dealt":
            require(player == viewer and set(event["cards"]) <= set(holes[viewer]))
        elif event["cards"]:
            require(kind in ("board_dealt", "reveal", "disclosure"))
            permitted = value["community_cards"] if kind == "board_dealt" else (
                holes[player] if player is not None else None)
            require(permitted is not None and set(event["cards"]) <= set(permitted))
        if kind == "reveal":
            require(player is not None and len(event["cards"]) == 2 and event["action"] is None)
            revealed[player] = event["cards"]
        elif kind == "disclosure":
            require(player is not None and event["action"] is not None)
            decision = event["action"]["kind"]
            require(decision in ("show", "muck"))
            require(len(event["cards"]) == (2 if decision == "show" else 0))
            if decision == "show":
                revealed[player] = event["cards"]
    if holes[1-viewer] is not None:
        require(revealed.get(1-viewer) == holes[1-viewer])


def validate_result(value, observation):
    shape(value, ("winners", "starting_stacks", "final_stacks", "net_chips", "reason"))
    require(type(value["winners"]) is list and 1 <= len(value["winners"]) <= 2)
    require(len(set(value["winners"])) == len(value["winners"]))
    for player in value["winners"]:
        seat(player)
    pair(value["starting_stacks"], 1)
    pair(value["final_stacks"])
    pair(value["net_chips"], None)
    choice(value["reason"], ("fold", "showdown"))
    require(observation["phase"] == "complete")
    require(value["starting_stacks"] == observation["starting_stacks"])
    require(value["final_stacks"] == observation["stacks"])
    require(value["net_chips"] == [value["final_stacks"][i]-value["starting_stacks"][i] for i in (0, 1)])
    require(sum(value["net_chips"]) == 0)


def validate_message(message):
    """Validate shape/values only; session order/correlation is separate."""
    try:
        json_values(message)
        shape(message, ("protocol_version", "type", "request_id", "session_id", "match_id",
                        "segment_id", "hand_id", "payload"))
        integer(message["protocol_version"], 1)
        version = message["protocol_version"]
        require(version in (1, 2), FaultCode.UNSUPPORTED_VERSION)
        kind = choice(message["type"], REQUESTS | REPLIES)
        for key in ("request_id", "session_id", "match_id", "segment_id"):
            identifier(message[key])
        if kind in ("initialize", "ready", "close"):
            require(message["hand_id"] is None)
        elif kind != "ack" or message["hand_id"] is not None:
            identifier(message["hand_id"])
        payload = message["payload"]
        if kind == "initialize":
            required = ("seat", "mode", "opponent_id", "metric_ids")
            if version == 2:
                required += ("metric_limits",)
            shape(payload, required, ("metric_slot_count",))
            if version == 2:
                MetricLimits(**shape(payload["metric_limits"], ("max_bytes", "max_values")))
            seat(payload["seat"])
            choice(payload["mode"], ("actions", "metrics"))
            identifier(payload["opponent_id"])
            count = integer(payload.get("metric_slot_count", DEFAULT_METRIC_SLOTS))
            require(type(payload["metric_ids"]) is list)
            for item in payload["metric_ids"]:
                identifier(item)
            require(len(set(payload["metric_ids"])) == len(payload["metric_ids"]))
            require(len(payload["metric_ids"]) == (count if payload["mode"] == "metrics" else 0))
        elif kind in ("ready", "ack", "close"):
            shape(payload, ())
        elif kind == "action":
            if version == 2 and type(payload) is dict and "values" in payload:
                metric_values(payload["values"])
                validate_action({key: item for key, item in payload.items() if key != "values"})
            else:
                validate_action(payload)
        elif kind == "metrics":
            shape(payload, ("values",))
            metric_values(payload["values"])
        else:
            shape(payload, ("observation", "result") if kind == "hand_end" else ("observation",))
            validate_observation(payload["observation"])
            if kind == "hand_end":
                validate_result(payload["result"], payload["observation"])
    except ProtocolError:
        raise
    except (TypeError, ValueError, KeyError, OverflowError, RecursionError):
        raise ProtocolError() from None
