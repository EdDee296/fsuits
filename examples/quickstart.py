"""Exercise the installed SDK on one synthetic decision in each mode."""
import json
from pathlib import Path
import subprocess
import sys

EXAMPLE = Path(__file__).with_name("price_reader.py")
FIRST = ["chips_to_call", "price_pct", "pot_bb", "on_button"]
SECOND = ["price_margin_pct", "stack_bb", "chips_to_call", "price_pct"]


def sample(game_mode, metric_ids, adapter=EXAMPLE):
    observation = dict(viewer=0, button=0, small_blind=1, big_blind=2,
                       starting_stacks=[200, 200], stacks=[199, 198], bets=[1, 2], pot=3,
                       community_cards=[], hole_cards=[["As", "Kh"], None], actor=0,
                       phase="betting", street="preflop", events=[],
                       legal_actions=[dict(kind=kind, min_amount=low, max_amount=high)
                                      for kind, low, high in (("fold", None, None),
                                                              ("call", None, None),
                                                              ("raise", 4, 200))])
    requests = []

    def add(kind, payload, hand=None):
        requests.append(dict(protocol_version=1, type=kind, hand_id=hand,
                             session_id="sample", segment_id="segment", match_id="match",
                             request_id=str(len(requests)), payload=payload))

    add("initialize", dict(seat=0, mode=game_mode, opponent_id="opponent",
                           metric_ids=metric_ids, metric_slot_count=len(metric_ids)))
    add("hand_start", dict(observation=observation), "hand")
    kind = "action_request" if game_mode == "actions" else "metrics_request"
    add(kind, dict(observation=observation), "hand")
    # The example jumps to a final snapshot after subsequent synthetic play.
    end = dict(observation, phase="complete", actor=None, legal_actions=[],
               bets=[0, 0], stacks=[202, 198], pot=0)
    result = dict(winners=[0], starting_stacks=[200, 200], final_stacks=[202, 198],
                  net_chips=[2, -2], reason="fold")
    add("hand_end", dict(observation=end, result=result), "hand")
    add("close", {})
    run = subprocess.run([sys.executable, "-I", "-m", "pbot_sdk.runner", str(adapter)],
                         input="".join(json.dumps(r) + "\n" for r in requests),
                         capture_output=True, text=True, timeout=10)
    if run.returncode:
        raise RuntimeError(run.stderr)
    replies = [json.loads(line) for line in run.stdout.splitlines()]
    expected = ["ready", "ack", "action" if game_mode == "actions" else "metrics", "ack", "ack"]
    if [r["type"] for r in replies] != expected:
        raise ValueError("Unexpected SDK lifecycle replies")
    return replies[2]["payload"], run.stderr


if __name__ == "__main__":
    for mode, ids in (("actions", []), ("metrics", FIRST), ("metrics", SECOND)):
        payload, _ = sample(mode, ids)
        print(json.dumps(payload, sort_keys=True))
