"""Meaning is separate from command selection and execution permissions."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from intent_support import CURRENT, meaning, response
from searchify.ai.command_planner import CommandPlanner
from searchify.ai.intent import understanding_from_data
from searchify.ai.intent_planning import directory_subject
from searchify.cli.actions import PlanError, Proposal, action_from_data
from searchify.cli.session import _validated
from searchify.core.directory_discovery import DirectoryIndex


class IntentSeparationTests(unittest.TestCase):
    def plan(self, value):
        client = Mock()
        client.post.return_value = response(value)
        return CommandPlanner(client).propose('can you tell me about this?', {}), client

    def test_directory_question_is_not_command_documentation(self):
        for name in ('Desktop', 'Research', 'Invoices'):
            with self.subTest(name=name):
                plan, client = self.plan(meaning('describe', 'directory', 'named', name, information='directory_metadata'))
                self.assertEqual(plan.action.name, 'inspect_folder')
                self.assertEqual(plan.action.get('directory'), name)
                self.assertEqual(plan.understanding.request_type, 'question')
                self.assertEqual(client.post.call_count, 1)

    def test_same_lead_in_capability_is_documentation(self):
        plan, client = self.plan(meaning('explain', 'capability', 'named', 'inspect', information='capability_docs'))
        self.assertIsNone(plan.action)
        self.assertEqual(plan.target, 'inspect_folder')
        self.assertEqual(client.post.call_count, 1)

    def test_current_directory_is_known_state(self):
        plan, _ = self.plan(meaning('locate', 'directory', 'current', information='known_state'))
        self.assertEqual(plan.topic, 'cwd')
        self.assertIsNone(plan.action)

    def test_explicit_directory_wins_over_extraneous_scope(self):
        value = meaning('describe', 'directory', 'named', 'Desktop', information='directory_metadata', scope=CURRENT)
        plan, _ = self.plan(value)
        self.assertEqual(plan.action.get('directory'), 'Desktop')
        self.assertEqual(directory_subject(plan.understanding).value, 'Desktop')

    def test_informal_file_request_uses_bounded_listing(self):
        client = Mock()
        client.post.return_value = response(meaning('find', 'file', information='directory_metadata', scope=CURRENT))
        plan = CommandPlanner(client).propose('can u find Python files here?', {})
        self.assertEqual(plan.action.name, 'inspect_folder')
        self.assertEqual(plan.after, 'show-python-files')

    def test_interpreter_cannot_return_executable_fields(self):
        for field in ('action', 'arguments', 'steps', 'requires_confirmation', 'shell'):
            value = meaning('describe', 'directory', 'current', information='directory_metadata')
            value[field] = 'sync'
            with self.subTest(field=field), self.assertRaises(PlanError):
                understanding_from_data(value)

    def test_docs_cannot_describe_filesystem(self):
        with self.assertRaises(PlanError):
            understanding_from_data(meaning('describe', 'directory', 'current', information='capability_docs'))

    def test_read_question_cannot_become_mutation(self):
        understood = understanding_from_data(meaning('describe', 'directory', 'current', information='directory_metadata'))
        with self.assertRaises(PlanError):
            _validated(Proposal(intent='command', action=action_from_data('sync', {}), understanding=understood))

    def test_handbook_matches_runtime_registry(self):
        from searchify.cli.capabilities import render_handbook
        document = Path(__file__).resolve().parents[1] / 'docs' / 'COMMAND_HANDBOOK.md'
        self.assertEqual(document.read_text(), render_handbook())

    def test_fuzzy_choice_requires_confirmation_and_can_cancel(self):
        from searchify.cli.location import DirectoryContext
        context = DirectoryContext()
        with patch('builtins.input', return_value='') as ask:
            with self.assertRaises(PlanError):
                context._choose((Path('/synthetic/Desktop'),), approximate=True)
            ask.assert_called_once()
        with patch('builtins.input', return_value='1') as ask:
            self.assertEqual(context._choose((Path('/synthetic/Desktop'),), approximate=True), Path('/synthetic/Desktop'))
            ask.assert_called_once()

    def test_fuzzy_discovery_is_marked_and_exact_preferred(self):
        with TemporaryDirectory() as root:
            base = Path(root).resolve()
            (base / 'Desktop').mkdir()
            index = DirectoryIndex(cwd=base, home=base, roots=[base])
            found = index.find('deesktop', roots=[base])
            self.assertTrue(found.approximate)
            self.assertEqual(found.matches, (base / 'Desktop',))
            (base / 'deesktop').mkdir()
            index.cache.clear()
            exact = index.find('deesktop', roots=[base])
            self.assertFalse(exact.approximate)
            self.assertEqual(exact.matches, (base / 'deesktop',))


if __name__ == '__main__':
    unittest.main()
