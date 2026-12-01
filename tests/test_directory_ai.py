"""Mixed-directory routing, durable policy, provider provenance and safe errors."""
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pipeline_support import FakeOllama, MemorySupabase, PipelineWorkspace
from searchify.ai.providers import RoleClient
from searchify.ai.summarizer import Summarizer
from searchify.config.ai_policy import AIConfig
from searchify.core.file_registry import FileRegistry
from searchify.core.scanner import DirectoryRules
from searchify.services.summary_service import SummaryService
from searchify.cli.app import main


class DirectoryAITests(unittest.TestCase):
    def test_cli_policy_survives_profiles_reregistration_and_restart(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve(); db = root/'index.db'
            with patch('searchify.cli.directories.local_paths', return_value=(db, root/'reports')):
                self.assertEqual(main(['dirs', 'add', str(root), '--ai', 'local-only']), 0)
                self.assertEqual(main(['dirs', 'configure', str(root), '--profile', 'documents']), 0)
                self.assertEqual(main(['dirs', 'add', str(root)]), 0)
            registry = FileRegistry(db)
            self.assertEqual(registry.rules(registry.directories()[0]['id']).ai, 'local-only')
            with patch('searchify.cli.directories.local_paths', return_value=(db, root/'reports')):
                self.assertEqual(main(['dirs', 'configure', str(root), '--ai', 'inherit']), 0)
            self.assertEqual(registry.rules(registry.directories()[0]['id']).ai, 'inherit')

    def test_mixed_directories_sync_and_standalone_cloud_failure_never_fallback(self):
        from searchify.ai.ollama_client import OllamaClient
        http, cloud = FakeOllama(), MemorySupabase()
        local = OllamaClient(retries=0); local.opener = http
        w = PipelineWorkspace(cloud, cloud.owner, local); self.addCleanup(w.close)
        w.register_and_index()
        private = w.base/'private'; private.mkdir()
        private.joinpath('private.txt').write_text('Synthetic private project handbook. SOURCE_CANARY_' + 'a'*64)
        w.registry.register(private, DirectoryRules(ai='local-only'))
        role = RoleClient('summarization', AIConfig(True, 'openai', 'synthetic-model'))
        role.local.opener = http
        w.sync.summarizer = Summarizer(role)
        w.sync.summary_service = None
        # Reuse checks must resolve the same effective role configuration.
        with patch('searchify.ai.openai_client.OpenAIClient.generate', return_value={
                 'response': 'Describes synthetic project business logic.', 'done': True}) as remote:
            result = w.sync.sync()
            self.assertEqual(result['completed'], 3)
            self.assertEqual(remote.call_count, 2)
            prompts = [call.args[0]['prompt'] for call in remote.call_args_list]
            self.assertFalse(any('private project' in prompt for prompt in prompts))
            self.assertEqual(w.sync.sync()['completed'], 0)
            self.assertEqual(remote.call_count, 2)
            private_summary = next(row for row in cloud.store['file_summaries'] if row['model_name'] != 'openai:synthetic-model')
            self.assertNotIn('SOURCE_CANARY_', private_summary['summary'])
            # Force standalone processing to encounter a cloud error; no local fallback.
            target = next(row for row in cloud.store['files'] if row['filename'] == 'invoice.py')
            target['summary_status'] = 'pending'
            cloud.store['file_summaries'] = [row for row in cloud.store['file_summaries'] if row['file_id'] != target['id']]
            before = len(http.calls)
            remote.side_effect = RuntimeError('SYNTHETIC_SECRET_do_not_display')
            processor = SummaryService(w.files, w.summaries, w.sync.summarizer, w.embeddings, w.registry.path)
            self.assertEqual(processor.process_pending()['failed'], 1)
            self.assertFalse(any(name == 'generate' for name, _ in http.calls[before:]))
            self.assertNotIn('SYNTHETIC_SECRET', json.dumps(processor.outcomes))

    def test_cloud_adapter_contract_redirect_block_and_error_redaction(self):
        from searchify.ai.openai_client import OpenAIClient, CloudAIError
        client = OpenAIClient('synthetic-model')
        payload = {'system': 'Describe synthetic data', 'prompt': 'Synthetic handbook', 'options': {'num_predict': 100}}
        response = io.BytesIO(json.dumps({'choices': [{'message': {'content': 'Derived description'}, 'finish_reason': 'stop'}]}).encode())
        with patch.dict(os.environ, {'SEARCHIFY_OPENAI_API_KEY': 'INVALID_SYNTHETIC_KEY'}), \
             patch.object(client.opener, 'open', return_value=response) as send:
            self.assertEqual(client.generate(payload, lambda: None)['response'], 'Derived description')
            request = send.call_args.args[0]
            self.assertEqual(request.full_url, 'https://api.openai.com/v1/chat/completions')
            self.assertFalse(json.loads(request.data)['store'])
            self.assertEqual(request.get_header('Authorization'), 'Bearer INVALID_SYNTHETIC_KEY')
        with patch.dict(os.environ, {'SEARCHIFY_OPENAI_API_KEY': 'INVALID_SYNTHETIC_KEY'}), \
             patch.object(client.opener, 'open', side_effect=RuntimeError('INVALID_SYNTHETIC_KEY')):
            with self.assertRaises(CloudAIError) as error:
                client.generate(payload, lambda: None)
            self.assertNotIn('INVALID_SYNTHETIC_KEY', str(error.exception))

    def test_last_transport_authorization_prevents_send_and_missing_key_is_safe(self):
        from searchify.ai.openai_client import OpenAIClient
        from searchify.config.ai_policy import AIPolicyError
        client = OpenAIClient('synthetic-model')
        payload = {'system': 'Synthetic', 'prompt': 'Synthetic', 'options': {'num_predict': 10}}
        checks = []
        def authorize():
            checks.append(True)
            if len(checks) == 2:
                raise AIPolicyError('Directory AI policy changed before transmission.')
        with patch.dict(os.environ, {'SEARCHIFY_OPENAI_API_KEY': 'INVALID_SYNTHETIC_KEY'}), \
             patch.object(client.opener, 'open') as send:
            with self.assertRaises(AIPolicyError):
                client.generate(payload, authorize)
            send.assert_not_called()
        with patch.dict(os.environ, {'SEARCHIFY_OPENAI_API_KEY': ''}), \
             patch.object(client.opener, 'open') as send:
            with self.assertRaises(AIPolicyError):
                client.generate(payload, lambda: None)
            send.assert_not_called()

    def test_cloud_redirect_is_an_error_without_fallback(self):
        from urllib.error import HTTPError
        from searchify.ai.openai_client import OpenAIClient, CloudAIError
        from searchify.ai.ollama_client import _NoRedirects
        client = OpenAIClient('synthetic-model')
        self.assertIsNone(_NoRedirects().redirect_request(None, None, 302, '', {}, 'https://example.invalid'))
        payload = {'system': 'Synthetic', 'prompt': 'Synthetic', 'options': {'num_predict': 10}}
        error = HTTPError('https://api.openai.com/v1/chat/completions', 302, 'synthetic redirect', {}, None)
        self.addCleanup(error.close)
        with patch.dict(os.environ, {'SEARCHIFY_OPENAI_API_KEY': 'INVALID_SYNTHETIC_KEY'}), \
             patch.object(client.opener, 'open', side_effect=error) as send:
            with self.assertRaises(CloudAIError) as raised:
                client.generate(payload, lambda: None)
            self.assertEqual(raised.exception.http_status, 302)
            send.assert_called_once()
