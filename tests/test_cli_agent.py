"""The local assistant cannot turn model text or approval hints into shell execution."""
from contextlib import redirect_stdout
from dataclasses import replace
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from searchify.ai.command_planner import CommandPlanner
from intent_support import meaning, response as model_response
from searchify.cli import session
from searchify.cli.actions import Action, PlanError, Proposal, action_from_data, explicit_command, proposal_from_data
from searchify.config.ai_policy import AIConfig, AIPolicyError
from searchify.config.settings import settings
from searchify.core.file_registry import FileRegistry


def proposal(name, **arguments):
    return Proposal(action=action_from_data(name, arguments))


class ActionTests(unittest.TestCase):
    def test_model_cannot_approve_chain_commands_or_inject_options(self):
        for value in (
            {'action': 'shell', 'arguments': {'command': 'rm -rf /synthetic'}},
            {'action': 'index', 'arguments': {}, 'approved': True},
            {'actions': [{'action': 'index', 'arguments': {}}]},
            {'action': 'search', 'arguments': {'query': 'notes', 'argv': ['other']}},
            {'action': 'search', 'arguments': {'query': 'notes', 'limit': True}},
            {'action': 'sync', 'arguments': {'retry_permanent': True}},
            {'action': 'configure_folder', 'arguments': {'directory': '/synthetic'}},
        ):
            with self.subTest(value=value), self.assertRaises(PlanError):
                proposal_from_data(value)

    def test_shell_characters_are_one_literal_search_argument(self):
        query = 'notes; touch /tmp/SYNTHETIC_NOT_EXECUTED $(echo example)'
        action = action_from_data('search', {'query': query})
        self.assertEqual(action.argv[-1], query)
        self.assertEqual(action.argv[0], 'search')
        self.assertIn("'notes;", action.command)

    def test_existing_commands_are_normalized_and_privacy_changes_are_explicit(self):
        self.assertEqual(explicit_command('searchify index').action.argv, ('index',))
        action = explicit_command('searchify dirs configure "/synthetic/my notes" --sync off --ai local-only').action
        self.assertIn('off', action.argv)
        self.assertIn('local-only', action.argv)
        action = explicit_command('searchify dirs remove /synthetic --yes').action
        self.assertEqual(action.argv, ('dirs', 'remove', '--yes', '--', '/synthetic'))
        with self.assertRaises(PlanError):
            explicit_command('searchify chat')
        with self.assertRaises(PlanError):
            explicit_command('searchify getting-started --interactive')

    def test_invalid_truncated_and_ambiguous_model_responses_do_not_produce_actions(self):
        client = Mock(model_name='synthetic-local-model')
        planner = CommandPlanner(client)
        for response in ({'done': False, 'response': '{}'}, {'done': True, 'response': 'not json'},
                         {'done': True, 'response': '[]'}, {'done': True, 'response': '{"action":"index"}'}):
            client.post.return_value = response
            with self.subTest(response=response), self.assertRaises(PlanError):
                planner.propose('index my files', {'folders': []})
        client.post.return_value = model_response(meaning('clarify', 'unknown', information='missing_input', request_type='clarification', question='Which folder should I add?'))
        self.assertIsNone(planner.propose('add a folder', {}).action)

    def test_leading_option_text_remains_a_literal_query(self):
        from searchify.cli.app import build_parser
        action = action_from_data('search', {'query': '--help'})
        parser, _ = build_parser()
        parsed = parser.parse_args(list(action.argv))
        self.assertEqual(parsed.query, '--help')
        self.assertEqual(parsed.command, 'search')



class SessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.source = self.base/'my notes'; self.source.mkdir()
        (self.source/'synthetic.txt').write_text('SOURCE_CANARY_SYNTHETIC_PRIVATE_CONTENT_1234567890')
        from searchify.cli.location import DirectoryContext
        from searchify.core.directory_discovery import DirectoryIndex
        guard = patch('searchify.cli.session.DirectoryContext', side_effect=lambda: DirectoryContext(DirectoryIndex(cwd=self.source, home=self.base, roots=[self.base])))
        guard.start(); self.addCleanup(guard.stop)
        guard = patch('searchify.cli.chat_history._read_exit_choice', return_value='')
        guard.start(); self.addCleanup(guard.stop)
        self.db = self.base/'index.db'
        config = replace(settings, LOCAL_DB_PATH=self.db, REPORTS_DIR=self.base/'reports',
                         REVIEWS_DIR=self.base/'reviews', PLANS_DIR=self.base/'plans',
                         SUPABASE_URL='', SUPABASE_KEY='', CLOUD_AI_ENABLED='false', SUMMARY_PROVIDER='ollama')
        for target, value in (
            ('searchify.config.settings.settings', config),
            ('searchify.cli.workspace.local_paths', lambda: (self.db, self.base/'reports')),
            ('searchify.cli.directories.local_paths', lambda: (self.db, self.base/'reports')),
            ('searchify.cli.output.is_interactive', lambda: True),
        ):
            guard = patch(target, value); guard.start(); self.addCleanup(guard.stop)
        from searchify import indexer
        guard = patch.object(indexer, 'DB_PATH', self.db); guard.start(); self.addCleanup(guard.stop)
        for target in ('socket.create_connection', 'socket.socket.connect', 'socket.socket.connect_ex'):
            guard = patch(target, side_effect=AssertionError('Unexpected network'))
            network = guard.start(); self.addCleanup(guard.stop); self.addCleanup(network.assert_not_called)

    def run_session(self, requests, approvals=(), planner=None):
        with patch('searchify.cli.session._read_request', side_effect=requests), \
             patch('builtins.input', side_effect=approvals), redirect_stdout(io.StringIO()) as output:
            code = session.run(SimpleNamespace(), planner=planner)
        return code, output.getvalue()

    def test_personal_question_never_becomes_recap_or_command(self):
        planner = Mock()
        with patch('searchify.cli.session.execute') as execute:
            code, text = self.run_session(
                ['hi', 'Whats my name?', 'no', '/exit'], planner=planner
            )
        self.assertEqual(code, 0)
        self.assertIn('haven’t shared your name', text)
        self.assertNotIn('THIS CHAT SO FAR', text)
        planner.propose.assert_not_called()
        execute.assert_not_called()

    def test_here_is_sent_to_planner_and_path_question_becomes_approved_overview(self):
        planner = Mock(); planner.propose.return_value = Proposal(question='Please specify the path.')
        (self.source/'README.md').write_text('SYNTHETIC_PRIVATE_README_CONTENT')
        _, text = self.run_session(['Which file here is most important?', '/exit'], ['yes'], planner)
        self.assertEqual(planner.propose.call_args.args[1]['location']['working_directory'], str(self.source))
        self.assertIn('searchify importance', text)
        self.assertIn('Before:', text)
        self.assertIn('Read-only folder command finished', text)
        self.assertIn('README.md', text)
        self.assertNotIn('Question: Please specify', text)
        self.assertNotIn('SYNTHETIC_PRIVATE_README_CONTENT', text)
        self.assertFalse(self.db.exists())

    def test_overview_fallback_still_requires_approval(self):
        planner = Mock(); planner.propose.return_value = Proposal(question='Which path?')
        with patch('searchify.cli.session.execute') as execute:
            _, text = self.run_session(['important file here', '/exit'], ['no'], planner)
        execute.assert_not_called()
        self.assertIn('Cancelled', text)

    def test_current_location_overrides_a_conflicting_model_path(self):
        other = self.base/'other'; other.mkdir()
        planner = Mock(); planner.propose.return_value = proposal('inspect_folder', directory=str(other))
        with patch('searchify.cli.session.execute', return_value=0) as execute:
            self.run_session(['inspect this folder', '/exit'], ['yes'], planner)
        self.assertEqual(execute.call_args.args[0].get('directory'), str(self.source))

    def test_new_absolute_target_is_not_overridden_by_previous_location(self):
        other = self.base/'other'; other.mkdir()
        planner = Mock(); planner.propose.side_effect = [proposal('inspect_folder', directory='here'),
                                                        proposal('add_folder', directory=str(other))]
        _, text = self.run_session(['inspect here', 'add ' + str(other), '/exit'], ['no', 'yes'], planner)
        self.assertEqual(FileRegistry(self.db).directories()[0]['path'], str(other))

    def test_importance_reads_only_after_permission_and_no_downgrade_to_listing(self):
        planner = Mock(); planner.propose.return_value = proposal('inspect_folder', directory=str(self.source))
        with patch('searchify.core.importance.read_source', side_effect=AssertionError('Unapproved source read')) as read:
            _, text = self.run_session(['which files here are most important?', '/exit'], ['n'], planner)
        read.assert_not_called()
        self.assertIn('searchify importance', text)
        self.assertIn('512 KiB total', ' '.join(text.split()))

    def test_literal_importance_yes_cannot_bypass_session_approval(self):
        with patch('searchify.cli.session.execute') as execute:
            _, text = self.run_session(['searchify importance --yes', '/exit'], ['n'])
        execute.assert_not_called()
        self.assertIn('Cancelled', text)

    def test_exit_help_is_local_and_can_exit_with_confirmation(self):
        planner = Mock()
        _, text = self.run_session(['how do I exit?'], ['y'], planner)
        planner.propose.assert_not_called()
        self.assertIn('/exit', text); self.assertIn('Goodbye', text)

    def test_exit_help_no_and_interrupt_keep_session_open(self):
        planner = Mock()
        for answer in ('n', '', KeyboardInterrupt()):
            with self.subTest(answer=type(answer).__name__):
                _, text = self.run_session(['How can I quit Searchify?', '/exit'], [answer], planner)
                self.assertIn('still in Searchify', text)
        planner.propose.assert_not_called()
        self.assertFalse(session.exit_help('How do I inspect an exit code?'))

    def test_natural_file_search_uses_actual_index_and_concise_answer(self):
        from searchify.ai.intent import Understanding, Subject

        FileRegistry(self.db).register(self.source)
        planned = proposal('search', query='synthetic')
        planner = Mock()
        planner.propose.return_value = replace(planned, understanding=Understanding(
            request_type='question', goal='find', subject=Subject('file', 'none'),
            information_needed=('indexed_metadata',), response_mode='action',
        ))
        self.run_session(['searchify index', '/exit'], ['yes'], planner)
        with patch('searchify.core.scanner.extract_content', side_effect=AssertionError('Unexpected content read')):
            code, text = self.run_session(
                ['Where are my synthetic notes?', '/exit'],
                ['yes'], planner,
            )
        self.assertEqual(code, 0)
        self.assertIn('possible matches', text)
        self.assertIn('synthetic.txt', text)
        self.assertIn('SEARCH RESULTS', text)
        self.assertIn('Filename', text)
        self.assertNotIn('SOURCE_CANARY_SYNTHETIC_PRIVATE_CONTENT', text)

    def test_semantic_search_conversation_uses_real_policy_filter_and_saved_description(self):
        from searchify.cli import legacy, presentation

        FileRegistry(self.db).register(self.source)
        self.run_session(['searchify index', '/exit'], ['yes'], Mock())
        rows = [
            {'path': str(self.source / 'synthetic.txt'), 'summary': 'Synthetic biology lecture notes.', 'similarity': 0.8},
            {'path': str(self.base / 'outside.txt'), 'summary': 'OUTSIDE_SYNTHETIC_MARKER', 'similarity': 0.9},
        ]
        with patch('searchify.services.search_service.SearchService') as service, \
             patch('searchify.core.scanner.extract_content', side_effect=AssertionError('Unexpected source read')), \
             redirect_stdout(io.StringIO()) as stream, presentation.response_format('conversation'):
            service.return_value.search.return_value = rows
            self.assertEqual(legacy.search(SimpleNamespace(query='biology notes', limit=10, semantic=True, details=False)), 0)
        self.assertIn('Synthetic biology lecture notes.', ' '.join(stream.getvalue().split()))
        self.assertNotIn('OUTSIDE_SYNTHETIC_MARKER', stream.getvalue())
        self.assertIn('SEARCH RESULTS', stream.getvalue())
        self.assertNotIn('SOURCE_CANARY_SYNTHETIC_PRIVATE_CONTENT', stream.getvalue())

    def test_documentation_lookup_dispatches_only_after_approval(self):
        from searchify.ai.intent import Understanding, Subject
        (self.source / 'docs').mkdir()
        (self.source / 'docs' / 'documentation.md').write_text('SYNTHETIC_DOCUMENTATION_BODY')
        planner = Mock()
        planner.propose.return_value = replace(
            proposal('inspect_folder', directory=str(self.source), documentation=True),
            understanding=Understanding('question', 'find', Subject('file', 'none'), ('documentation_files',)),
        )
        _, cancelled = self.run_session(['Find project documentation', '/exit'], ['no'], planner)
        self.assertNotIn('documentation.md', cancelled)
        _, approved = self.run_session(['Find project documentation', '/exit'], ['yes'], planner)
        self.assertIn('documentation.md', approved)
        self.assertNotIn('SYNTHETIC_DOCUMENTATION_BODY', approved)
        self.assertNotIn('No subfolders were opened', approved)

    def test_search_retains_selected_folder_and_excludes_other_root(self):
        from searchify.ai.intent import Understanding, Subject
        other = self.base / 'other'
        other.mkdir()
        (other / 'synthetic_other.txt').write_text('OTHER_SYNTHETIC_BODY')
        registry = FileRegistry(self.db)
        registry.register(self.source)
        registry.register(other)
        self.run_session(['searchify index', '/exit'], ['yes',], Mock())
        planner = Mock()
        planner.propose.side_effect = [
            proposal('inspect_folder', directory=str(self.source)),
            replace(proposal('search', query='synthetic'), understanding=Understanding(
                'question', 'find', Subject('file', 'none'), ('indexed_metadata',), response_format='paragraph',
            )),
        ]
        _, text = self.run_session(['Inspect this folder', 'Find my synthetic file', '/exit'], ['yes', 'yes'], planner)
        self.assertIn('synthetic.txt', text)
        self.assertNotIn('synthetic_other.txt', text)
        self.assertIn('--directory=', text)
        self.assertNotIn('Query: synthetic. Search:', text)

    def test_scan_menu_uses_trusted_cli_without_model_and_does_not_read_on_decline(self):
        with patch('searchify.cli.content_review.read_source') as reader:
            planner = Mock()
            _, text = self.run_session(['/scan', '/exit'], ['yes', '4'], planner)
        planner.propose.assert_not_called()
        reader.assert_not_called()
        self.assertIn('particular folders', text)
        self.assertIn('Particular candidate files', text)
        self.assertIn('No contents were read', text)

    def test_approved_documentation_content_review_recommends_guide(self):
        import shlex
        (self.source / 'docs').mkdir()
        (self.source / 'docs' / 'DEVELOPER_GUIDE.md').write_text('# Developer Guide\n## Architecture\n## Execution flow\nSYNTHETIC_PRIVATE_DOC_BODY')
        planner = Mock()
        _, text = self.run_session([
            'searchify inspect --documentation --read-contents ' + shlex.quote(str(self.source)), '/exit'
        ], ['yes', '1', 'yes'], planner)
        planner.propose.assert_not_called()
        self.assertIn('I suggest starting with', text)
        self.assertIn('DEVELOPER_GUIDE.md', text)
        self.assertNotIn('SYNTHETIC_PRIVATE_DOC_BODY', text)

    def test_feedback_reuses_only_after_two_successful_acknowledged_results(self):
        FileRegistry(self.db).register(self.source)
        self.run_session(['searchify index', '/exit'], ['yes'], Mock())
        planner = Mock()
        planner.propose.return_value = proposal('search', query='synthetic')
        with patch('searchify.cli.session.execute', wraps=session.execute) as execute:
            _, text = self.run_session([
                'Find synthetic notes', 'thanks', 'Find synthetic notes', 'good',
                'Find synthetic notes', '/feedback', '/exit'
            ], ['yes', 'yes', 'yes'], planner)
        self.assertEqual(planner.propose.call_count, 2)
        self.assertEqual(execute.call_count, 3)
        self.assertIn('previously acknowledged route', text)
        self.assertIn('1 confirmed', text)

    def test_cached_feedback_route_still_needs_approval_and_can_be_reset(self):
        FileRegistry(self.db).register(self.source)
        self.run_session(['searchify index', '/exit'], ['yes'], Mock())
        planner = Mock()
        planner.propose.return_value = proposal('search', query='synthetic')
        with patch('searchify.cli.session.execute', wraps=session.execute) as execute:
            _, text = self.run_session([
                'Find synthetic notes', 'thanks', 'Find synthetic notes', 'good',
                'Find synthetic notes', '/feedback reset', 'Find synthetic notes', '/exit'
            ], ['yes', 'yes', 'no', 'yes'], planner)
        self.assertEqual(planner.propose.call_count, 3)
        self.assertEqual(execute.call_count, 3)
        self.assertIn('Cancelled', text)
        self.assertIn('0 confirmed', text)

    def test_thanks_for_help_is_not_feedback_for_an_earlier_file_result(self):
        FileRegistry(self.db).register(self.source)
        self.run_session(['searchify index', '/exit'], ['yes'], Mock())
        planner = Mock()
        planner.propose.return_value = proposal('search', query='synthetic')
        self.run_session([
            'Find synthetic notes', '/help', 'thanks',
            'Find synthetic notes', 'good', 'Find synthetic notes', '/exit'
        ], ['yes', 'yes', 'yes'], planner)
        self.assertEqual(planner.propose.call_count, 3)

    def test_app_explanation_needs_no_model_or_operation(self):
        planner = Mock()
        with patch('searchify.cli.session.execute') as execute:
            _, text = self.run_session([
                'can you tell me what searchify does?', '/exit'
            ], planner=planner)
        planner.propose.assert_not_called()
        execute.assert_not_called()
        self.assertIn('Searchify helps you find and understand local files', text)
        self.assertNotIn('Clarification requires', text)

    def test_search_report_details_do_not_replan_reexecute_or_read_sources(self):
        FileRegistry(self.db).register(self.source)
        planner = Mock()
        with patch('searchify.cli.session.execute', wraps=session.execute) as execute:
            _, text = self.run_session(['searchify index', 'searchify search synthetic', '/details 1', '/exit'],
                                       ['yes', 'yes'], planner)
        planner.propose.assert_not_called()
        self.assertEqual(execute.call_count, 2)
        self.assertIn('SEARCH RESULTS', text)
        self.assertIn('DETAILS', text)
        self.assertIn('synthetic.txt', text)
        self.assertNotIn('SOURCE_CANARY_SYNTHETIC_PRIVATE_CONTENT', text)

    def test_cancel_and_eof_never_execute_or_create_an_index(self):
        planner = Mock(); planner.propose.return_value = proposal('add_folder', directory=str(self.source))
        for approval in ('', 'no', 'yes; something', EOFError()):
            with self.subTest(approval=type(approval).__name__), patch('searchify.cli.session.execute') as execute:
                code, text = self.run_session(['add my folder', '/exit'], [approval], planner)
                self.assertEqual(code, 0)
                execute.assert_not_called()
                self.assertFalse(self.db.exists())
                self.assertIn('Cancelled', text)

    def test_approved_registration_has_before_expected_after_and_real_policy(self):
        planner = Mock(); planner.propose.return_value = proposal('add_folder', directory=str(self.source))
        with patch('searchify.core.scanner.extract_content', side_effect=AssertionError('Source read before approval')):
            code, text = self.run_session(['add my folder', '/exit'], ['yes'], planner)
        self.assertEqual(code, 0)
        registry = FileRegistry(self.db)
        self.assertEqual(registry.rules(registry.directories()[0]['id']).ai, 'local-only')
        self.assertEqual(registry.metadata(), {})
        self.assertLess(text.index('Before:'), text.index('Registered directory'))
        self.assertIn('Expected:', text)
        self.assertIn('Folder settings verified.', text)
        self.assertNotIn('SOURCE_CANARY_SYNTHETIC_PRIVATE_CONTENT', json.dumps(planner.propose.call_args.args[1]))

    def test_explicit_index_and_search_dispatch_the_real_cli_without_a_model(self):
        FileRegistry(self.db).register(self.source)
        planner = Mock()
        code, text = self.run_session(['searchify index', 'searchify search synthetic', '/exit'], ['yes', 'yes'], planner)
        self.assertEqual(code, 0)
        planner.propose.assert_not_called()
        self.assertEqual(len(FileRegistry(self.db).metadata()), 1)
        self.assertIn('synthetic.txt', text)
        self.assertNotIn('SOURCE_CANARY_SYNTHETIC_PRIVATE_CONTENT', text)

    def test_missing_target_is_blocked_without_asking_for_approval(self):
        planner = Mock(); planner.propose.return_value = proposal('add_folder', directory=str(self.base/'missing'))
        with patch('searchify.cli.session._read_request', side_effect=['add missing', '/exit']), \
             patch('builtins.input') as approval, patch('searchify.cli.session.execute') as execute, \
             redirect_stdout(io.StringIO()) as output:
            session.run(SimpleNamespace(), planner)
        approval.assert_not_called(); execute.assert_not_called()
        self.assertIn('PLAN STOPPED', output.getvalue())

    def test_workspace_changes_after_preview_invalidate_approval(self):
        other = self.base/'other'; other.mkdir()
        planner = Mock(); planner.propose.return_value = proposal('add_folder', directory=str(self.source))
        def approve():
            FileRegistry(self.db).register(other)
            return 'yes'
        with patch('searchify.cli.session._read_request', side_effect=['add my folder', '/exit']), \
             patch('builtins.input', side_effect=lambda prompt: approve()), \
             patch('searchify.cli.session.execute') as execute, redirect_stdout(io.StringIO()) as output:
            session.run(SimpleNamespace(), planner)
        execute.assert_not_called()
        self.assertIn('changed while approval was pending', output.getvalue())
        self.assertEqual([row['path'] for row in FileRegistry(self.db).directories()], [str(other)])

    def test_model_cannot_substitute_argv_after_the_action_is_validated(self):
        FileRegistry(self.db).register(self.source)
        planner = Mock()
        planner.propose.return_value = Proposal(action=Action('index', (), ('arbitrary-shell', 'payload')))
        with patch('searchify.cli.session.execute', return_value=1) as execute:
            _, text = self.run_session(['refresh the index', '/exit'], ['yes'], planner)
        self.assertEqual(execute.call_args.args[0].argv, ('index',))
        self.assertNotIn('arbitrary-shell', text)
        self.assertIn('exit code 1', text)

    def test_sensitive_input_and_provider_errors_are_not_echoed_or_executed(self):
        secret = 'sk-INVALID_SYNTHETIC_ONLY_1234567890'
        planner = Mock(); planner.propose.side_effect = RuntimeError(secret)
        with patch('searchify.cli.session.execute') as execute:
            _, text = self.run_session([secret, 'find notes', '/exit'], planner=planner)
        execute.assert_not_called()
        self.assertEqual(planner.propose.call_count, 1)
        self.assertNotIn(secret, text)
        self.assertIn('could not complete', text)

    def test_chat_in_a_pipe_never_prompts_or_loads_workspace(self):
        with patch('searchify.cli.output.is_interactive', return_value=False), \
             patch('searchify.cli.session.capture') as capture, patch('builtins.input') as prompt, \
             redirect_stdout(io.StringIO()):
            self.assertEqual(session.run(SimpleNamespace()), 2)
        capture.assert_not_called(); prompt.assert_not_called()


    def test_clarification_reply_keeps_the_pending_intent_in_memory(self):
        planner = Mock()
        planner.propose.side_effect = [Proposal(question='Which folder should I add?'),
                                      proposal('add_folder', directory=str(self.source))]
        _, text = self.run_session(['add a folder', str(self.source), '/exit'], ['yes'], planner)
        context = planner.propose.call_args_list[1].args[1]
        self.assertEqual(context['clarification_history'][0]['request'], 'add a folder')
        self.assertIn('Folder settings verified', text)

    def test_explicit_remove_yes_still_requires_session_approval(self):
        FileRegistry(self.db).register(self.source)
        with patch('searchify.cli.session.execute') as execute:
            self.run_session(['searchify dirs remove "' + str(self.source) + '" --yes', '/exit'], ['no'])
        execute.assert_not_called()
        self.assertEqual(len(FileRegistry(self.db).directories()), 1)

    def test_ctrl_c_cancels_input_without_closing_the_session(self):
        with patch('searchify.cli.session._read_request', side_effect=[KeyboardInterrupt(), '/exit']) as request, \
             redirect_stdout(io.StringIO()) as output:
            self.assertEqual(session.run(SimpleNamespace()), 0)
        self.assertEqual(request.call_count, 2)
        self.assertIn('Input cancelled', output.getvalue())


    def test_after_checks_do_not_claim_an_incomplete_sync_is_finished(self):
        from searchify.cli.action_review import capture, verify
        before = capture()
        counts = (('completed', 0), ('failed', 0), ('stale', 0), ('skipped', 1), ('total', 1))
        after = replace(before, report_id='synthetic-new-report', report_counts=counts, remaining=3)
        complete, checks = verify(action_from_data('sync', {}), before, after, 0)
        self.assertFalse(complete)
        self.assertIn('3', checks[-1])
        complete, checks = verify(action_from_data('sync', {}), before, before, 0)
        self.assertFalse(complete)
        self.assertIn('no new saved sync report', checks[0])
        complete, checks = verify(action_from_data('sync', {'dry_run': True}), before, before, 0)
        self.assertTrue(complete)
        self.assertIn('unchanged', checks[0])

    def test_existing_registration_is_not_reset_by_an_add_request(self):
        from searchify.core.scanner import DirectoryRules
        registry = FileRegistry(self.db)
        registry.register(self.source, DirectoryRules.preset('android'))
        planner = Mock(); planner.propose.return_value = proposal('add_folder', directory=str(self.source))
        with patch('searchify.cli.session.execute') as execute:
            _, text = self.run_session(['add my folder', '/exit'], planner=planner)
        execute.assert_not_called()
        self.assertIn('already registered', text)
        self.assertEqual(registry.rules(registry.directories()[0]['id']).profile, 'android')



class PlannerPrivacyTests(unittest.TestCase):
    def test_command_planning_stays_local_with_global_cloud_opt_in_and_no_fallback(self):
        from searchify.ai.providers import RoleClient
        guards = []
        for target in ('socket.create_connection', 'socket.socket.connect', 'socket.socket.connect_ex',
                       'searchify.ai.openai_client.OpenAIClient.generate'):
            guard = patch(target, side_effect=AssertionError('Forbidden outbound AI/network'))
            boundary = guard.start(); guards.append(boundary); self.addCleanup(guard.stop)
        role = RoleClient('command-planning', AIConfig(True, 'openai'))
        response = io.BytesIO(json.dumps({'done': True, 'response': json.dumps(meaning('refresh', 'workspace', information='change_state', request_type='task'))}).encode())
        with patch.object(role.local.opener, 'open', return_value=response) as local:
            plan = CommandPlanner(role).propose('refresh my file index', {'folders': []})
        self.assertEqual(plan.action.name, 'index')
        self.assertTrue(local.call_args.args[0].full_url.startswith(role.host + '/'))
        with patch.object(role.local, 'post', side_effect=ConnectionError('synthetic local failure')):
            with self.assertRaises(ConnectionError):
                CommandPlanner(role).propose('refresh my file index', {})
        for boundary in guards:
            boundary.assert_not_called()
        with self.assertRaises(AIPolicyError):
            AIConfig(command_provider='openai').validate()


    def test_missing_command_model_is_reported_and_rejected(self):
        from searchify.ai.providers import RoleClient
        from searchify.services.health_service import HealthService
        with patch('searchify.ai.providers.settings', replace(settings, COMMAND_MODEL='')), \
             patch('searchify.ai.providers.OllamaClient') as transport:
            with self.assertRaises(AIPolicyError):
                RoleClient('command-planning')
            transport.assert_not_called()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            config = replace(settings, COMMAND_MODEL='synthetic-missing-model', SUPABASE_URL='', SUPABASE_KEY='',
                             LOCAL_DB_PATH=root/'index.db', REPORTS_DIR=root/'reports', REVIEWS_DIR=root/'reviews')
            service = HealthService(root/'index.db', root/'reports', config)
            response = {'status': 'available', 'http_status': 200,
                        'data': {'models': [{'name': settings.SUMMARY_MODEL}, {'name': settings.EMBEDDING_MODEL}]}}
            with patch('searchify.services.health_service.request_json', return_value=response):
                state = service.snapshot(offline=False)
            command = next(row for row in state['ai_policy']['roles'] if row[0] == 'Command planning')
            self.assertEqual(command[3], 'model missing')
