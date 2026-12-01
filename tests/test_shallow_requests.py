"""Explicit read boundaries survive wrong model choices and folder resolution."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import os
import unittest
from unittest.mock import Mock, patch

from intent_support import meaning, response
from searchify.ai.command_planner import CommandPlanner
from searchify.ai.intent import Subject
from searchify.ai.request_limits import enforce_limits, explicit_limits
from searchify.cli.actions import PlanError, Proposal, action_from_data
from searchify.cli.discovery import inspect_folder
from searchify.cli.execution import show_review
from searchify.cli.action_review import Review
from searchify.cli.location import DirectoryContext
from searchify.core.directory_discovery import DirectoryIndex

REQUEST = 'can you inspect just the outer directories of the desktop folder? do not peek inside'


class ShallowRequestTests(unittest.TestCase):
    def test_explicit_limits_do_not_depend_on_model(self):
        self.assertEqual(set(explicit_limits(REQUEST)), {'immediate_only', 'no_content', 'directories_only'})
        for phrase in ("don't peek inside", 'dont go deeper', 'top-level only', 'no recursion'):
            self.assertIn('immediate_only', explicit_limits(phrase))

    def test_wrong_sync_classification_still_produces_shallow_inspect(self):
        client = Mock()
        client.post.return_value = response(meaning('sync', 'directory', 'named', 'Desktop', information='change_state'))
        plan = CommandPlanner(client).propose(REQUEST, {})
        self.assertEqual(plan.action.name, 'inspect_folder')
        self.assertTrue(plan.action.get('directories_only'))
        self.assertEqual(client.post.call_count, 1)

    def test_injected_sync_and_sequences_fail_before_discovery(self):
        for plan in (Proposal(action=action_from_data('sync', {'dry_run': True})),
                     Proposal(steps=(action_from_data('inspect_folder', {}), action_from_data('importance', {})))):
            with self.subTest(plan=plan), self.assertRaisesRegex(PlanError, 'Nothing was run'):
                enforce_limits(plan, REQUEST)

    def test_model_cannot_omit_directory_filter(self):
        plan = enforce_limits(Proposal(action=action_from_data('inspect_folder', {})), REQUEST)
        self.assertTrue(plan.action.get('directories_only'))

    def test_resolver_never_enumerates_inside_target(self):
        with TemporaryDirectory() as root:
            base = Path(root).resolve()
            (base/'Desktop').mkdir()
            cwd = base/'Project'; cwd.mkdir()
            context = DirectoryContext(DirectoryIndex(cwd=cwd, home=base, roots=[base]))
            with patch('os.scandir', side_effect=AssertionError('No enumeration during path resolution')):
                result = context.prepare_target(Subject('directory', 'named', 'Desktop'), (), shallow=True)
            self.assertEqual(result['resolved_directory'], str(base/'Desktop'))
            with patch('os.scandir', side_effect=AssertionError('No recursive fallback')):
                with self.assertRaisesRegex(PlanError, 'full path'):
                    context.prepare_target(Subject('directory', 'named', 'Unknown'), (), shallow=True)

    def test_directory_listing_opens_only_requested_directory(self):
        with TemporaryDirectory() as root:
            base = Path(root).resolve()
            (base/'Visible').mkdir()
            (base/'Visible'/'DO_NOT_READ.txt').write_text('SYNTHETIC_CANARY_NOT_FOR_READING')
            (base/'file.txt').write_text('SYNTHETIC_PRIVATE_CONTENT')
            real_scan = os.scandir
            def scan(path):
                self.assertEqual(Path(path), base)
                return real_scan(path)
            with patch('os.scandir', side_effect=scan) as scanned, \
                 patch.object(Path, 'read_text', side_effect=AssertionError('No contents')), \
                 patch('searchify.cli.output.is_interactive', return_value=False), redirect_stdout(StringIO()) as out:
                result = inspect_folder(SimpleNamespace(directory=str(base), limit=30, directories_only=True))
            self.assertEqual(result, 0)
            scanned.assert_called_once()
            self.assertIn('Visible/', out.getvalue())
            self.assertNotIn('file.txt', out.getvalue())
            self.assertNotIn('DO_NOT_READ', out.getvalue())

    def test_block_reason_is_main_message_and_wrong_command_not_proposed(self):
        action = action_from_data('sync', {'dry_run': True})
        with patch('searchify.cli.output.is_interactive', return_value=False), redirect_stdout(StringIO()) as out:
            show_review(action, Review((), (), 'You asked about one folder, but this would check every folder you added.'))
        text = out.getvalue()
        self.assertIn('PLAN STOPPED', text)
        self.assertIn('Nothing was run', text)
        self.assertIn('Why:', text)
        self.assertNotIn('Command:', text)

    def test_plan_explains_read_boundary(self):
        with patch('searchify.cli.output.is_interactive', return_value=False), redirect_stdout(StringIO()) as out:
            show_review(action_from_data('inspect_folder', {'directory': '/synthetic/Desktop', 'directories_only': True}), Review((), ()))
        self.assertIn('One level only', out.getvalue())
        self.assertIn('won’t open subfolders', out.getvalue())
