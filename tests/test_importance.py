"""Synthetic project evidence and permission/security boundaries."""
from contextlib import redirect_stdout
from dataclasses import replace
import io
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from searchify.cli.actions import explicit_command
from searchify.cli.importance import run
from searchify.core import importance


class ImportanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        (self.root/'demo').mkdir()
        self.write('pyproject.toml', '[project.scripts]\ndemo = "demo.main:main"\n')
        self.write('README.md', '# Synthetic project\nStart with `demo/main.py`.\n')
        self.write('demo/main.py', 'from .engine import work\ndef main():\n    return work()\nif __name__ == "__main__":\n    main()\n')
        self.write('demo/engine.py', 'from . import shared\ndef work():\n    return shared.VALUE\n')
        self.write('demo/shared.py', 'VALUE = "SYNTHETIC_PRIVATE_LITERAL_12345"\n')
        self.write('demo/helper.py', 'from .engine import work\n')
        for target in ('socket.create_connection', 'socket.socket.connect', 'socket.socket.connect_ex'):
            guard = patch(target, side_effect=AssertionError('Analysis attempted network'))
            mock = guard.start(); self.addCleanup(guard.stop); self.addCleanup(mock.assert_not_called)

    def write(self, relative, text):
        path = self.root/relative; path.parent.mkdir(parents=True, exist_ok=True); path.write_text(text)
        return path

    def args(self, **values):
        return SimpleNamespace(**dict(directory=str(self.root), limit=5, yes=False, **values))

    def test_inventory_and_cancel_never_read_contents(self):
        with patch('searchify.core.importance.read_source', side_effect=AssertionError('Unapproved read')), \
             patch('searchify.cli.output.is_interactive', return_value=True), \
             patch('builtins.input', return_value='n'), redirect_stdout(io.StringIO()) as stream:
            selected = importance.inventory(self.root)
            self.assertTrue(selected.paths)
            self.assertEqual(run(self.args()), 0)
        self.assertIn('No file contents were read', stream.getvalue())

    def test_noninteractive_reading_requires_explicit_yes(self):
        with patch('searchify.core.importance.read_source') as read, \
             patch('searchify.cli.output.is_interactive', return_value=False), redirect_stdout(io.StringIO()):
            self.assertEqual(run(self.args()), 2)
        read.assert_not_called()

    def test_ranking_uses_real_entry_and_relative_import_evidence(self):
        selected = importance.inventory(self.root)
        first = importance.analyze(selected); second = importance.analyze(selected)
        self.assertEqual(first, second)
        self.assertEqual(first.ranked[0].path, 'demo/main.py')
        entry = first.ranked[0]
        self.assertTrue(any('pyproject.toml:2' in reason for reason in entry.reasons))
        self.assertTrue(any('README.md:2' in reason for reason in entry.reasons))
        engine = next(item for item in first.ranked if item.path == 'demo/engine.py')
        self.assertTrue(any('Imported by 2 analyzed local modules' in reason for reason in engine.reasons))
        shared = next(item for item in first.ranked if item.path == 'demo/shared.py')
        self.assertTrue(any('demo/engine.py:1' in reason for reason in shared.reasons))
        self.assertNotIn('SYNTHETIC_PRIVATE_LITERAL', repr(first))

    def test_protected_links_and_special_files_are_never_read(self):
        for name in ('.env', '.env.py', 'credentials.py', 'private.key', '.aws/secret.py', 'tests/fixture.py'):
            self.write(name, 'SYNTHETIC_SECRET_ONLY')
        original = self.write('ordinary.py', 'VALUE = 1\n')
        (self.root/'link.py').symlink_to(original)
        os.link(original, self.root/'hardlink.py')
        os.mkfifo(self.root/'pipe.py')
        selected = importance.inventory(self.root)
        for path in selected.paths:
            self.assertNotIn('credentials', str(path)); self.assertNotIn('.env', str(path))
            self.assertNotIn('tests', path.parts); self.assertNotEqual(path.name, 'link.py')
        result = importance.analyze(selected)
        self.assertGreaterEqual(result.skipped, 2)
        self.assertFalse(any(item.path in ('hardlink.py', 'ordinary.py', 'pipe.py') for item in result.ranked))

    def test_changed_to_symlink_after_inventory_fails_closed(self):
        source = self.write('race.py', 'VALUE = 1\n')
        selected = importance.inventory(self.root)
        source.unlink(); source.symlink_to(self.root/'demo/main.py')
        result = importance.analyze(selected)
        self.assertGreaterEqual(result.skipped, 1)
        self.assertFalse(any(item.path == 'race.py' for item in result.ranked))

    def test_file_and_total_limits_include_invalid_text_bytes(self):
        for number in range(5):
            self.write(f'large{number}.md', 'x'*1000)
        selected = importance.inventory(self.root)
        with patch.object(importance, 'TOTAL_BYTES', 120), patch.object(importance, 'FILE_BYTES', 100):
            result = importance.analyze(selected)
        self.assertLessEqual(result.bytes_read, 120)
        self.assertGreater(result.truncated, 0)
        self.assertTrue(result.limited)
        binary = self.root/'bad.py'; binary.write_bytes(b'\xff'*200)
        with patch.object(importance, 'TOTAL_BYTES', 40):
            result = importance.analyze(replace(selected, paths=(Path('bad.py'), Path('README.md'))))
        self.assertEqual(result.bytes_read, 40)
        self.assertEqual(result.read, 0)
        self.assertTrue(result.limited)

    def test_invalid_python_and_empty_results_are_honest(self):
        self.write('demo/broken.py', 'def invalid(:\n')
        selected = importance.inventory(self.root)
        result = importance.analyze(selected)
        self.assertGreater(result.skipped, 0)
        self.assertFalse(any(item.path == 'demo/broken.py' for item in result.ranked))
        with redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(run(SimpleNamespace(directory=str(self.root), limit=5, yes=True)), 0)
        text = stream.getvalue()
        self.assertIn('Criteria:', text); self.assertIn('pyproject.toml:2', text)
        self.assertIn('Partial review', text); self.assertNotIn('SYNTHETIC_PRIVATE_LITERAL', text)

    def test_src_layout_and_inventory_count_limits(self):
        self.write('src/sample/main.py', 'from .engine import work\n')
        self.write('src/sample/engine.py', 'def work():\n    return 1\n')
        result = importance.analyze(importance.inventory(self.root))
        engine = next(item for item in result.ranked if item.path == 'src/sample/engine.py')
        self.assertTrue(any('src/sample/main.py:1' in reason for reason in engine.reasons))
        with patch.object(importance, 'MAX_FILES', 2):
            selected = importance.inventory(self.root)
        self.assertEqual(len(selected.paths), 2)
        self.assertTrue(selected.limited)

    def test_analysis_never_executes_sources(self):
        marker = self.root/'MUST_NOT_EXIST'
        self.write('danger.py', 'raise RuntimeError("SYNTHETIC_ONLY")\n' +
                   'open(' + repr(str(marker)) + ', "w").write("executed")\n')
        importance.analyze(importance.inventory(self.root))
        self.assertFalse(marker.exists())

    def test_progress_reports_actual_checked_files(self):
        selected = importance.inventory(self.root)
        events = []
        result = importance.analyze(selected, progress=lambda current, total: events.append((current, total)))
        self.assertEqual(events, [(number, len(selected.paths)) for number in range(1, len(selected.paths)+1)])
        self.assertEqual(result.read, len(selected.paths))

    def test_native_command_is_a_closed_approved_action(self):
        action = explicit_command('searchify importance --yes').action
        self.assertEqual(action.name, 'importance')
        self.assertIn('--yes', action.argv)
