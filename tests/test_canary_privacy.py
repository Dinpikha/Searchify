"""Real corpus -> indexing/sync -> audited persistence, with synthetic boundaries."""
import io
from contextlib import redirect_stdout
import unittest

from corpus import CorpusConfig, synthetic_corpus
from pipeline_support import MemorySupabase, FakeOllama, PipelineWorkspace
from privacy_support import audit_local, audit_remote, assert_no_canaries


class CanaryPrivacyTests(unittest.TestCase):
    def test_corpus_success_failure_retry_and_legacy_fts_purge(self):
        for failure in ('none', 'embedding', 'echo', 'persistence'):
            with self.subTest(failure=failure), synthetic_corpus(CorpusConfig(files_per_group=10)) as corpus:
                cloud, http = MemorySupabase(), FakeOllama()
                cloud.store.update({name: [] for name in ('file_chunks', 'file_embeddings',
                                    'query_history', 'query_file_matches', 'index_jobs')})
                from searchify.ai.ollama_client import OllamaClient
                client = OllamaClient(retries=0)
                client.opener = http
                workspace = PipelineWorkspace(cloud, cloud.owner, client)
                self.addCleanup(workspace.close)
                self.addCleanup(lambda http=http: [error.close() for error in http.errors])
                workspace.root = corpus.root
                workspace.canaries = list(corpus.canaries)
                workspace.audit.canaries = workspace.canaries
                # The oracle is deliberately not written into the registered tree.
                with redirect_stdout(io.StringIO()):
                    workspace.register_and_index()
                with workspace.registry.connection(True) as connection:
                    connection.execute('CREATE VIRTUAL TABLE file_search USING fts5(content)')
                    connection.execute('INSERT INTO file_search VALUES(?)', (corpus.canaries[0],))
                if failure == 'embedding':
                    http.fail_embedding_for = 'weather'
                elif failure == 'persistence':
                    cloud.failures.append(('file_summary_embeddings', 'upsert', RuntimeError(corpus.canaries[0])))
                original = workspace.summarizer.summarize
                if failure == 'echo':
                    workspace.summarizer.summarize = lambda content, filename: next(
                        marker for marker in corpus.canaries if marker in content)
                first = workspace.sync.sync()
                self.assertGreater(first['failed'] if failure != 'none' else first['completed'], 0)
                if failure == 'echo':
                    self.assertTrue(all(row['error']['stage'] == 'summarization'
                        for row in first['report']['outcomes'] if row['outcome'] == 'failed'))
                audit_local(self, workspace.registry, workspace.base / 'reports', corpus.canaries)
                audit_remote(self, cloud, cloud.owner, corpus.canaries)
                assert_no_canaries(self, corpus.canaries, workspace.audit.writes)
                workspace.summarizer.summarize = original
                http.fail_embedding_for = None
                retried = workspace.sync.sync(retry_failed=True, retry_permanent=True)
                self.assertEqual(retried['failed'], 0)
                audit_local(self, workspace.registry, workspace.base / 'reports', corpus.canaries)
                audit_remote(self, cloud, cloud.owner, corpus.canaries)
                self.assertEqual(workspace.sync.sync()['completed'], 0)
                workspace.close()

    def test_audit_detects_intentional_leaks_including_json_and_vectors(self):
        marker = 'SOURCE_CANARY_synthetic_negative_control'
        for value in ({'metadata': marker}, {'embedding': marker}, {'error': marker}, marker.encode()):
            with self.subTest(value=type(value).__name__), self.assertRaises(AssertionError):
                assert_no_canaries(self, (marker,), value)
