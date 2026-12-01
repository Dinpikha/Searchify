"""Real sync/summarize/query paths: fail fast on any unmocked network access."""
import io
import json
import unittest
from unittest.mock import patch

from pipeline_support import FakeOllama, MemorySupabase, PipelineWorkspace
from searchify.ai.providers import RoleClient, directory_scope
from searchify.ai.summarizer import Summarizer
from searchify.ai.embeddings import Embeddings
from searchify.config.ai_policy import AIConfig, AIPolicyError
from searchify.core.scanner import DirectoryRules
from searchify.intelligence.embeddings import QueryEmbeddings


class AIPrivacyTests(unittest.TestCase):
    def setUp(self):
        for target in ('socket.create_connection', 'socket.socket.connect', 'socket.socket.connect_ex'):
            guard = patch(target, side_effect=AssertionError('Unexpected outbound network request'))
            guard.start(); self.addCleanup(guard.stop)
        forbidden = patch('searchify.ai.openai_client.OpenAIClient.generate', side_effect=AssertionError('Cloud AI attempted'))
        boundary = forbidden.start()
        self.addCleanup(forbidden.stop)
        self.addCleanup(boundary.assert_not_called)
        self.http = FakeOllama()
        self.addCleanup(lambda: [error.close() for error in self.http.errors])
        local = RoleClient('summarization')
        local.local.opener = self.http
        self.workspace = PipelineWorkspace(MemorySupabase(), 'unused', local.local)
        # Workspace repository owner must match its fake authenticated client.
        owner = self.workspace.audit.client.owner
        self.workspace.files.owner_id = self.workspace.summaries.owner_id = owner
        self.addCleanup(self.workspace.close)
        self.summary_client = local
        self.embed_client = RoleClient('embeddings')
        self.embed_client.local.opener = self.http
        self.workspace.summarizer = Summarizer(local)
        self.workspace.embeddings = Embeddings(self.embed_client)
        self.workspace.sync.summarizer = self.workspace.summarizer
        self.workspace.sync.embeddings = self.workspace.embeddings
        self.workspace.sync.summary_service = None
        self.workspace.register_and_index()

    def test_disabled_cloud_sync_standalone_and_query_use_local_role_clients(self):
        w = self.workspace
        self.assertEqual(w.sync.sync()['completed'], 2)
        self.assertEqual(w.sync.summary_service.process_pending()['completed'], 0)
        self.assertEqual(len(QueryEmbeddings(self.embed_client).embed('invoice billing')), 768)
        self.assertTrue(any(endpoint == 'generate' for endpoint, _ in self.http.calls))
        w.assert_private(self)

    def test_local_outage_does_not_fall_back_to_cloud(self):
        with patch.object(self.summary_client.local, 'post', side_effect=ConnectionError('synthetic failure')) as failed:
            result = self.workspace.sync.sync()
        self.assertEqual(result['failed'], 2)
        self.assertEqual(failed.call_count, 2)
        self.assertEqual(self.workspace.sync.summary_service.process_pending(retry_failed=True)['completed'], 2)

    def test_malformed_model_output_fails_and_standalone_retry_stays_local(self):
        original = self.http.open
        def malformed(request, timeout=None):
            if request.full_url.endswith('/api/generate'):
                return io.BytesIO(json.dumps({'response': 'synthetic partial', 'done': False}).encode())
            return original(request, timeout)
        with patch.object(self.http, 'open', side_effect=malformed):
            self.assertEqual(self.workspace.sync.sync()['failed'], 2)
        self.assertEqual(self.workspace.sync.summary_service.process_pending(retry_failed=True)['completed'], 2)

    def test_cloud_selection_without_opt_in_fails_before_any_transport(self):
        with patch('searchify.ai.providers.OllamaClient') as transport:
            with self.assertRaises(AIPolicyError):
                RoleClient('summarization', AIConfig(False, 'openai'))
            transport.assert_not_called()

    def test_policy_is_rechecked_between_chunk_transmissions(self):
        w = self.workspace
        root_id = w.registry.directories()[0]['id']
        selected = RoleClient('summarization', AIConfig(True, 'openai'))
        selected.local.opener = self.http
        w.registry.save_rules(root_id, DirectoryRules(ai='local-only'))
        with directory_scope(w.registry, w.root/'invoice.py'):
            self.assertEqual(selected.model_name, self.summary_client.model_name)
            selected.post('/api/generate', {'model': selected.model_name, 'prompt': 'invoice.py'})
            w.registry.save_rules(root_id, DirectoryRules(ai='inherit'))
            with self.assertRaises(AIPolicyError):
                _ = selected.model_name
            # Policy changes must abort a running file, never silently switch providers.
            with self.assertRaises((AIPolicyError, AssertionError)):
                selected.post('/api/generate', {})
