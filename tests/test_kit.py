import json
from contextlib import redirect_stderr
from io import StringIO
import random
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import fsuits
import poker_toolkit
from pbot_packages import PackageError
from pbot_packages import build_package, inspect_package
from pbot_sdk.bundle import pack_sdk
from pbot_wire.schema import validate_observation
from pbot_wire.reply import CORRELATION, RESPONSE_TYPES
from poker_toolkit.cli import main
from poker_toolkit.compare import Role
from poker_toolkit.table import Table, shuffled_cards


class ToolkitTest(unittest.TestCase):
    def test_public_facade_exports_existing_helpers(self):
        self.assertEqual(set(fsuits.__all__), {'PackageError', 'inspect_package', 'pack_sdk'})
        self.assertIs(fsuits.PackageError, PackageError)
        self.assertIs(fsuits.inspect_package, inspect_package)
        self.assertIs(fsuits.pack_sdk, pack_sdk)

    def test_non_windows_check_and_compare_report_host_requirement(self):
        for command in ('check', 'compare'):
            with self.subTest(command=command), patch('sys.platform', 'linux'), redirect_stderr(StringIO()) as error:
                self.assertEqual(main([command, 'unused']), 1)
                self.assertIn('requires standard 64-bit Windows CPython 3.14', error.getvalue())

    def test_unsupported_python_reports_requirement_before_cli_import(self):
        for command in ('check', 'compare'):
            with (self.subTest(command=command), patch('sys.argv', ['fsuits', command, 'unused']),
                  patch('sys.version_info', (3, 13)), redirect_stderr(StringIO()) as error):
                self.assertEqual(poker_toolkit.main(), 1)
                self.assertIn('require Windows x64 with standard CPython 3.14', error.getvalue())

    def test_shared_decision_budget_is_used_only_for_requests(self):
        for settings, seconds in (({}, 1), ({'PBOT_LIVE_BOT_SECONDS': '4'}, 4)):
            with self.subTest(seconds=seconds), patch.dict('os.environ', settings, clear=True):
                pipe = Mock()
                pipe.exchange.side_effect = lambda request, **_: {
                    **{key: request[key] for key in CORRELATION}, 'type': RESPONSE_TYPES[request['type']], 'payload': {},
                }
                role = Role(pipe, 0, 'match', 'segment', (), 'opponent',
                            {'compatibility': {'protocol_version': 1}, 'metrics': ()})
                for callback in ('hand_start', 'action_request', 'metrics_request', 'close'):
                    role.exchange(callback, {})
                self.assertEqual([call.kwargs['timeout'] for call in pipe.exchange.call_args_list],
                                 [10, 2, seconds, seconds, 2])

    def test_private_metrics_in_check_and_both_comparison_segments(self):
        with TemporaryDirectory() as parent:
            root = Path(parent)
            candidate, opponent = root / 'candidate', root / 'opponent'
            for project, key in ((candidate, 'candidate_private'), (opponent, 'opponent_private')):
                self.assertEqual(main(['example', str(project)]), 0)
                manifest = project / 'manifest.json'
                recipe = json.loads(manifest.read_text(encoding='utf-8'))
                recipe['compatibility']['protocol_version'] = 2
                recipe['metrics'].append({'id': key, 'label': key, 'description': 'Fixture metric'})
                manifest.write_text(json.dumps(recipe), encoding='utf-8')
                strategy = project / 'price_reader.py'
                with strategy.open('a', encoding='utf-8') as handle:
                    handle.write(f"\n_decide = decide\n_metrics = metrics\n"
                                 f"def decide(game):\n"
                                 f"    action = _decide(game)\n"
                                 f"    action = {{'kind': action}} if isinstance(action, str) else action\n"
                                 f"    return action | {{'values': {{{key!r}: 0.75}}}}\n"
                                 f"def metrics(game, ids):\n"
                                 f"    return _metrics(game, [i for i in ids if i != {key!r}]) | {{{key!r}: 0.75}}\n")
            check = root / 'check.json'
            self.assertEqual(main(['check', str(candidate), '--report', str(check)]), 0)
            decision_metrics = json.loads(check.read_text(encoding='utf-8'))['decision_metrics']
            self.assertEqual({item['role'] for item in decision_metrics['decisions']}, {'assistant', 'defender'})
            self.assertTrue(all('candidate_private' in item['values'] for item in decision_metrics['decisions']))
            comparison = root / 'comparison.json'
            self.assertEqual(main(['compare', str(candidate), '--baseline', 'tight', '--previous', str(opponent),
                                   '--pairs', '1', '--report', str(comparison)]), 0)
            results = json.loads(comparison.read_text(encoding='utf-8'))
            self.assertNotIn('opponent_private', str(results))
            for row in results['opponents']:
                self.assertEqual({item['segment_id'] for item in row['decision_metrics']['decisions']}, {'0', '1'})

    def test_fold_and_explicit_show(self):
        table = Table(1, shuffled_cards(3))
        self.assertEqual(table.actor, 1)
        self.assertIsNone(table.observe(0)['hole_cards'][1])
        table.act({'kind': 'fold'})
        self.assertEqual(table.actor, 0)
        table.act({'kind': 'show'})
        self.assertEqual(table.result()['net_chips'], [1, -1])
        for seat in (0, 1):
            validate_observation(table.observe(seat))
        self.assertIsNotNone(table.observe(1)['hole_cards'][0])
        self.assertIsNone(table.observe(0)['hole_cards'][1])

    def test_all_ins_and_seeded_legal_observations(self):
        rng = random.Random(37)
        for index in range(200):
            table = Table(index % 2, shuffled_cards(index))
            while table.actor is not None:
                observation = table.observe(table.actor)
                validate_observation(observation)
                choice = rng.choice(observation['legal_actions'])
                action = {'kind': choice['kind']}
                if choice['kind'] in ('raise', 'bet'):
                    action['amount'] = choice['min_amount']
                table.act(action)
            self.assertEqual(sum(table.result()['net_chips']), 0)
            for seat in (0, 1):
                validate_observation(table.observe(seat))

    def test_example_builds_a_hosted_sdk_package(self):
        with TemporaryDirectory() as parent:
            project = Path(parent) / 'my-bot'
            output = Path(parent) / 'ready.pbot'
            self.assertEqual(main(['example', str(project)]), 0)
            self.assertEqual(main(['package', str(project), '-o', str(output)]), 0)
            manifest = inspect_package(output).manifest.to_dict()
            self.assertEqual(manifest['runtime']['profile'], 'secure.cpython-3.14-linux-amd64-cpu-v1')
            self.assertEqual(manifest['entrypoint']['path'], 'pbot_sdk/runner.py')
            self.assertEqual(main(['package', str(project), '-o', str(output)]), 1)
            unpackaged = Path(parent) / 'without-sdk.pbot'
            build_package(project, unpackaged)
            self.assertEqual(main(['check', str(unpackaged)]), 1)
