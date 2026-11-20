"""Run against the installed wheel from a standalone source checkout."""
from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory
import unittest

sample = run_path(str(Path(__file__).resolve().parents[1] / "examples/quickstart.py"))


class CallbackTests(unittest.TestCase):
    def test_price_decision_and_two_selections(self):
        self.assertEqual(sample["sample"]("actions", [])[0], {"kind": "call"})
        expected = dict(chips_to_call=1, price_pct=25, pot_bb=1.5, on_button=1,
                        stack_bb=99.5, price_margin_pct=0)
        for ids in (sample["FIRST"], sample["SECOND"]):
            self.assertEqual(sample["sample"]("metrics", ids)[0],
                             {"values": {key: expected[key] for key in ids}})

    def test_import_and_inference_prints_and_legal_raise(self):
        with TemporaryDirectory() as root:
            adapter = Path(root) / "strategy.py"
            adapter.write_text(
                "print('imported')\n"
                "def initialize(data): print(data['mode'])\n"
                "def decide(game):\n"
                "    print('thinking')\n"
                "    raise_to = next(a for a in game['legal_actions'] if a['kind'] == 'raise')\n"
                "    return {'kind': 'raise', 'amount': raise_to['min_amount']}\n"
                "def hand_end(data): print(data['result']['reason'])\n", encoding="utf-8")
            reply, diagnostics = sample["sample"]("actions", [], adapter)
            self.assertEqual(reply, {"kind": "raise", "amount": 4})
            self.assertEqual(diagnostics.splitlines(), ["imported", "actions", "thinking", "fold"])
