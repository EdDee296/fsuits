import json
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import fsuits
from pbot_packages import PackageError, inspect_package
from pbot_sdk.bundle import pack_sdk
from poker_toolkit.cli import main


class ToolkitTest(unittest.TestCase):
    def test_public_facade_exports_existing_helpers(self):
        self.assertEqual(set(fsuits.__all__), {'pack_sdk', 'inspect_package', 'PackageError'})
        self.assertIs(fsuits.pack_sdk, pack_sdk)
        self.assertIs(fsuits.inspect_package, inspect_package)
        self.assertIs(fsuits.PackageError, PackageError)

    def test_example_builds_a_hosted_sdk_package(self):
        with TemporaryDirectory() as parent:
            project = Path(parent) / 'my-bot'
            output = Path(parent) / 'ready.pbot'
            self.assertEqual(main(['example', str(project)]), 0)
            recipe = json.loads((project / 'manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(recipe['runtime']['profile'], 'secure.cpython-3.14-linux-amd64-cpu-v1')
            with redirect_stderr(StringIO()) as error:
                self.assertEqual(main(['package', str(project), '-o', str(output)]), 0)
            self.assertEqual(error.getvalue(), '')
            manifest = inspect_package(output).manifest.to_dict()
            self.assertEqual(manifest['runtime'], recipe['runtime'])
            self.assertEqual(manifest['entrypoint'], {'path': 'pbot_sdk/runner.py', 'args': ['price_reader.py']})
            with redirect_stderr(StringIO()):
                self.assertEqual(main(['package', str(project), '-o', str(output)]), 1)

    def test_package_warns_about_missing_callbacks_without_executing_the_adapter(self):
        warning = 'warning: adapter/hooks.py has no top-level callback named '
        cases = (
            ('def decide(game):\n    def metrics(game, ids): pass\n', warning + 'metrics\n'),
            ('from absent import decide as other\n', warning + 'decide, metrics\n'),
            ('from absent import choose as decide\nfrom absent import metrics\n', ''),
            ('import decide.callbacks\nimport absent as metrics\n', ''),
            ('decide, metrics = make_callbacks()\n', ''),
        )
        for source, expected in cases:
            with self.subTest(source=source):
                message = self.package_adapter('raise AssertionError("adapter executed")\n' + source)
                self.assertEqual(message, expected)

    def test_package_warns_when_adapter_cannot_be_parsed(self):
        message = self.package_adapter('def decide(\n')
        self.assertIn('warning: could not inspect top-level callbacks in adapter/hooks.py', message)

    def package_adapter(self, source):
        with TemporaryDirectory() as parent:
            project = Path(parent) / 'my-bot'
            output = Path(parent) / 'ready.pbot'
            self.assertEqual(main(['example', str(project)]), 0)
            adapter = project / 'adapter' / 'hooks.py'
            adapter.parent.mkdir()
            adapter.write_text(source, encoding='utf-8')
            recipe_path = project / 'manifest.json'
            recipe = json.loads(recipe_path.read_text(encoding='utf-8'))
            recipe['entrypoint']['path'] = 'adapter/hooks.py'
            recipe['files']['adapter/hooks.py'] = {'role': 'code'}
            recipe_path.write_text(json.dumps(recipe), encoding='utf-8')
            with redirect_stderr(StringIO()) as error:
                self.assertEqual(main(['package', str(project), '-o', str(output)]), 0)
            manifest = inspect_package(output).manifest.to_dict()
            self.assertEqual(manifest['entrypoint']['args'], ['adapter/hooks.py'])
            return error.getvalue()
