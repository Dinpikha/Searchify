"""Presentation stays compact, safe, accessible and independent of retrieval."""
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from rich.console import Console
from searchify.cli import output, presentation as ui
from searchify.cli.importance import run as importance_run
from searchify.core.importance import RankedFile, Analysis


class PresentationTests(unittest.TestCase):
    def setUp(self):
        ui.clear_report()
        self.addCleanup(ui.clear_report)

    def render(self, width=80):
        stream = io.StringIO()
        console = Console(file=stream, width=width, color_system=None)
        with patch('searchify.cli.output._console', return_value=console), patch('searchify.cli.output.is_interactive', return_value=True):
            ui.report('SEARCH RESULTS', summary=(('Search', 'Filename · 1 match shown'),),
                      columns=('#', 'File', 'Location'), rows=[('1', 'invoice.txt', '/synthetic/documents')],
                      details=[('invoice.txt', '/synthetic/documents/invoice.txt')],
                      notes=('Local · read-only',), next_step='/details 1')
        return stream.getvalue()

    def test_long_paths_abbreviate_components_and_preserve_full_details(self):
        value = '/synthetic/' + 'very-long-folder-name/'*5 + 'documents/invoice.txt'
        label = ui.compact_path(value, 32)
        self.assertTrue(label.startswith('…/'))
        self.assertTrue(label.endswith('invoice.txt'))
        self.assertLessEqual(len(label), 32)

    def test_report_has_visual_hierarchy_and_is_compact(self):
        text = self.render()
        for expected in ('SEARCH RESULTS', 'invoice.txt', 'Location', 'Next:', '/details 1'):
            self.assertIn(expected, text)
        self.assertLessEqual(len(text.splitlines()), 20)
        self.assertNotIn('\x1b', text)

    def test_narrow_terminal_wraps_without_color(self):
        text = self.render(40)
        self.assertTrue(all(len(line) <= 40 for line in text.splitlines()))
        self.assertIn('invoice.txt', text)
        self.assertNotIn('\x1b', text)

    def test_details_are_cached_sanitized_and_need_no_io_or_permission(self):
        secret = 'sk-INVALID_SYNTHETIC_SECRET_12345'
        with patch('searchify.cli.output._console', return_value=None), patch('searchify.cli.output.is_interactive', return_value=True), redirect_stdout(io.StringIO()):
            ui.report('RESULTS', columns=('File',), rows=[('[red]example[/red]',)],
                      details=[('Evidence ' + secret,)], extra_details=('Verified static signal',))
        with patch('builtins.input', side_effect=AssertionError('prompt')), \
             patch('builtins.open', side_effect=AssertionError('source read')), \
             patch('socket.socket.connect', side_effect=AssertionError('network')), \
             patch('searchify.cli.output._console', return_value=None), redirect_stdout(io.StringIO()) as stream:
            ui.show_details('1')
        self.assertNotIn(secret, stream.getvalue())
        self.assertIn('[redacted]', stream.getvalue())
        self.assertIn('Verified static signal', stream.getvalue())

    def test_empty_details_bad_selection_and_clear_are_actionable(self):
        with patch('searchify.cli.output._console', return_value=None), redirect_stdout(io.StringIO()) as stream:
            ui.show_details()
        self.assertIn('No report yet', stream.getvalue())
        self.render()
        with patch('searchify.cli.output._console', return_value=None), redirect_stdout(io.StringIO()) as stream:
            ui.show_details('999')
        self.assertIn('Choose a result number', stream.getvalue())
        ui.clear_report()
        with patch('searchify.cli.output._console', return_value=None), redirect_stdout(io.StringIO()) as stream:
            ui.show_details()
        self.assertIn('No report yet', stream.getvalue())

    def test_script_progress_is_silent_and_plain_terminal_has_no_animation(self):
        with patch('searchify.cli.output.is_interactive', return_value=False), redirect_stdout(io.StringIO()) as stream:
            with ui.activity('Searching') as active:
                active.update(1, 3)
        self.assertEqual(stream.getvalue(), '')
        with patch.dict(os.environ, {'NO_COLOR': '1'}), \
             patch('searchify.cli.output.is_interactive', return_value=True), \
             patch('searchify.cli.output._console', return_value=None), \
             patch('rich.progress.Progress') as progress, redirect_stdout(io.StringIO()) as stream:
            with ui.activity('Searching') as active:
                active.update(1, 3)
        progress.assert_not_called()
        self.assertEqual(len(stream.getvalue().splitlines()), 1)
        self.assertNotIn('\x1b', stream.getvalue())

    def test_live_progress_stops_on_failure_and_uses_actual_counts(self):
        console = Console(file=io.StringIO(), force_terminal=True)
        environment = dict(os.environ); environment.pop('NO_COLOR', None); environment['TERM'] = 'xterm'
        with patch.dict(os.environ, environment, clear=True), \
             patch('searchify.cli.output.is_interactive', return_value=True), \
             patch('searchify.cli.output._console', return_value=console), \
             patch('rich.progress.Progress') as progress, \
             patch('rich.live.Live') as display:
            live = progress.return_value
            live.add_task.return_value = 7
            with self.assertRaises(RuntimeError):
                with ui.activity('Reviewing') as active:
                    active.update(2, 9)
                    raise RuntimeError('synthetic failure')
        live.update.assert_called_once_with(7, description='Reviewing · 2/9 checked')
        display.return_value.__exit__.assert_called_once()
        self.assertIsNone(live.add_task.call_args.kwargs['total'])

    def test_importance_compact_report_and_opt_in_evidence(self):
        item = RankedFile('demo/main.py', 20, ('Declared command (pyproject.toml:2)', 'Defines main (demo/main.py:3)'))
        analysis = Analysis((item,), 2, 0, 0, 100, False)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            for details in (False, True):
                stream = io.StringIO(); console = Console(file=stream, width=80, color_system=None)
                with patch('searchify.cli.output.is_interactive', return_value=True), \
                     patch('searchify.cli.output._console', return_value=console), \
                     patch('searchify.cli.importance.analyze', return_value=analysis):
                    self.assertEqual(importance_run(SimpleNamespace(directory=str(root), yes=True, limit=5, details=details)), 0)
                text = stream.getvalue()
                self.assertIn('FILES TO UNDERSTAND FIRST', text)
                self.assertIn('2 files', text)
                self.assertEqual('Defines main' in text, details)
                if not details:
                    self.assertLessEqual(len(text.splitlines()), 20)
