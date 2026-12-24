"""Compact, truthful navigation with no implicit setup, processing or credential reads."""
from contextlib import redirect_stdout, redirect_stderr
from dataclasses import replace
import io
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from searchify.cli import home, onboarding, workspace
from searchify.cli.app import build_parser, main
from searchify.cli.output import _console
from searchify.config.settings import settings
from searchify.core.file_registry import FileRegistry
from searchify.services.health_service import HealthService


def snapshot(**updates):
    value = {
        'local_database': 'not created', 'directories': [], 'indexed_files': 0,
        'ai_policy': {'cloud_access': 'disabled', 'roles': [['Summarization', 'Ollama', 'Local', 'not checked']]},
        'statuses': {'failed': 0}, 'remaining': 0, 'last_sync': None,
        'last_successful_sync': None, 'errors': [],
    }
    value.update(updates)
    return value


class HomeTests(unittest.TestCase):
    def render(self, value):
        output = io.StringIO()
        with redirect_stdout(output):
            home.render(value)
        return output.getvalue()

    def test_first_run_has_one_next_step_and_no_invented_readiness(self):
        text = self.render(snapshot())
        self.assertIn('Registered directories: 0', text)
        self.assertIn('Indexed file records: not created yet', text)
        self.assertIn('Next: searchify getting-started --interactive', text)
        self.assertIn('Provider readiness: not checked', text)
        self.assertNotIn('768', text)
        self.assertLessEqual(len(text.splitlines()), 22)

    def test_failure_unknown_and_cloud_states_give_honest_directions(self):
        folders = [{'rules': {'ai': 'local-only'}}]
        text = self.render(snapshot(local_database='available', directories=folders,
                                   indexed_files=7, statuses={'failed': 2}))
        self.assertIn('Indexed file records: 7', text)
        self.assertIn('2 file(s) need attention', text)
        self.assertIn('Next: searchify report --verbose', text)
        self.assertIn('1 local-only override(s)', text)
        text = self.render(snapshot(local_database='unavailable', indexed_files=None))
        self.assertIn('Registered directories: unknown', text)
        self.assertIn('Indexed file records: unknown', text)
        self.assertIn('Next: searchify doctor --offline', text)
        text = self.render(snapshot(ai_policy={'cloud_access': 'enabled (explicit opt-in)',
                                              'roles': [['Summarization', 'OpenAI', 'Cloud', 'not checked']]}))
        self.assertIn('cloud; folder restrictions apply', text)
        self.assertNotIn('AI configured: Ollama', text)

    def test_interactive_home_uses_real_metadata_without_writes_or_network(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve(); db = base/'missing.db'
            config = replace(settings, LOCAL_DB_PATH=db, REPORTS_DIR=base/'reports', REVIEWS_DIR=base/'reviews')
            service = HealthService(db, base/'reports', settings=config)
            with patch('searchify.cli.output.is_interactive', return_value=True), \
                 patch('searchify.services.health_service.HealthService', return_value=service), \
                 patch('searchify.cli.workspace.local_paths', return_value=(db, base/'reports')), \
                 patch('searchify.services.health_service.request_json', side_effect=AssertionError('network')), \
                 patch('searchify.core.scanner.extract_content', side_effect=AssertionError('source read')), \
                 redirect_stdout(io.StringIO()) as output:
                self.assertEqual(workspace.welcome(SimpleNamespace()), 0)
            self.assertIn('No folders added yet', output.getvalue())
            self.assertFalse(db.exists())
            self.assertEqual(list(base.iterdir()), [])


class GuideTests(unittest.TestCase):
    def test_root_help_lists_only_registered_commands_and_context_has_examples(self):
        parser, pages = build_parser()
        guide = parser.format_help()
        for topic in pages:
            if len(topic) == 1:
                self.assertIn(topic[0], guide)
        self.assertIn('START HERE', guide)
        self.assertIn('searchify dirs add', pages[('dirs', 'add')].format_help())
        self.assertIn('Local-only controls AI', pages[('dirs', 'configure')].format_help())
        self.assertNotIn('--file-type', guide)
        self.assertNotIn('--modified-after', guide)

    def test_typo_suggests_a_real_command_and_errors_redact_secrets(self):
        with redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit) as raised:
            main(['syncc'])
        self.assertEqual(raised.exception.code, 2)
        self.assertIn('Try: searchify sync --help', error.getvalue())
        secret = 'INVALID_SYNTHETIC_CREDENTIAL_12345'
        with patch.dict(os.environ, {'SEARCHIFY_OPENAI_API_KEY': secret}), \
             redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit):
            main([secret])
        self.assertNotIn(secret, error.getvalue())

    def test_read_only_guides_never_prompt_or_mutate_settings(self):
        with patch('builtins.input', side_effect=AssertionError('unexpected prompt')), \
             patch('searchify.cli.directories.add', side_effect=AssertionError('registration')):
            for topic in ('setup', 'privacy', 'providers'):
                with redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(onboarding.run(SimpleNamespace(interactive=False, topic=topic)), 0)
                self.assertIn('searchify', output.getvalue())
        self.assertIn('Local-only does not disable', '\n'.join(onboarding.GUIDES['privacy']))

    def test_interactive_flag_in_a_pipe_never_prompts(self):
        with patch('searchify.cli.onboarding.is_interactive', return_value=False), \
             patch('builtins.input') as prompt, redirect_stderr(io.StringIO()) as error:
            self.assertEqual(onboarding.run(SimpleNamespace(interactive=True)), 2)
            prompt.assert_not_called()
        self.assertIn('copyable commands', error.getvalue())

    def test_walkthrough_registers_only_after_confirmation_with_local_default(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve(); source = base/'my notes'; source.mkdir()
            db = base/'index.db'
            with patch('searchify.cli.onboarding.is_interactive', return_value=True), \
                 patch('searchify.cli.directories.local_paths', return_value=(db, base/'reports')), \
                 patch('builtins.input', side_effect=[str(source), '', 'y']), \
                 patch('searchify.services.sync_service.SyncService.sync', side_effect=AssertionError('sync')), \
                 redirect_stdout(io.StringIO()):
                self.assertEqual(onboarding.run(SimpleNamespace(interactive=True)), 0)
            registry = FileRegistry(db)
            self.assertEqual(registry.rules(registry.directories()[0]['id']).ai, 'local-only')
            self.assertEqual(registry.metadata(), {})
            self.assertFalse((base/'reports').exists())

    def test_decline_or_eof_leaves_folder_unregistered(self):
        with tempfile.TemporaryDirectory() as temp:
            for answers in ([temp, '', ''], [temp, '', EOFError()]):
                with patch('searchify.cli.onboarding.is_interactive', return_value=True), \
                     patch('builtins.input', side_effect=answers), \
                     patch('searchify.cli.directories.add') as add, redirect_stdout(io.StringIO()):
                    self.assertEqual(onboarding.run(SimpleNamespace(interactive=True)), 0)
                    add.assert_not_called()

    def test_no_color_or_terminal_clearing_in_compact_banner(self):
        from searchify.ui.mascot import show_banner
        for environment in ({'NO_COLOR': '1'}, {'TERM': 'dumb'}):
            with patch.dict(os.environ, environment), patch('searchify.ui.mascot.is_interactive', return_value=True), \
                 redirect_stdout(io.StringIO()) as output:
                _console.cache_clear()
                show_banner()
            self.assertEqual(output.getvalue().strip(), 'SEARCHIFY')
            self.assertNotIn('\x1b', output.getvalue())
        _console.cache_clear()

    def test_compact_progress_hides_per_file_noise_but_keeps_failures_actionable(self):
        from searchify.cli.sync import ProgressDisplay
        with patch('searchify.cli.output.is_interactive', return_value=True), redirect_stdout(io.StringIO()) as output:
            display = ProgressDisplay()
            display('private-file.txt', 'processing')
            display('private-file.txt', 'failed')
            display.final_summary({'report': {'counts': {'completed': 1, 'failed': 1, 'stale': 0, 'skipped': 2}, 'run_errors': []}})
        text = output.getvalue()
        self.assertNotIn('private-file.txt', text)
        self.assertIn('SYNC SUMMARY', text)
        self.assertIn('Failed:', text)
        self.assertIn('STORAGE DETAILS', text)
        self.assertIn('searchify report --verbose', text)
        self.assertLessEqual(len(text.splitlines()), 32)

    def test_small_terminal_wraps_home_and_help_without_color(self):
        from rich.console import Console
        from searchify.cli.output import line
        output = io.StringIO()
        console = Console(file=output, width=40, color_system=None)
        with patch('searchify.cli.output._console', return_value=console), \
             patch('searchify.cli.output.is_interactive', return_value=True):
            home.render(snapshot())
        self.assertTrue(all(len(row) <= 40 for row in output.getvalue().splitlines()))
        self.assertIn('getting-started', output.getvalue())
        with patch('searchify.cli.guide.shutil.get_terminal_size', return_value=os.terminal_size((40, 24))):
            parser, _ = build_parser()
            text = parser.format_help()
        # Command descriptions wrap; copyable command examples remain intact.
        self.assertIn('getting-started', text)
        self.assertIn('PRIVACY & HELP', text)
        self.assertNotIn('\x1b', text)

    def test_plain_fallback_keeps_navigation_without_rich(self):
        with patch('searchify.cli.output._console', return_value=None), redirect_stdout(io.StringIO()) as output:
            home.render(snapshot())
        self.assertIn('Next: searchify getting-started --interactive', output.getvalue())
        self.assertNotIn('\x1b', output.getvalue())
