"""No cloud adapter exists until the fail-closed policy boundary is verified."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from searchify.config.ai_policy import AIConfig, AIPolicyError
from searchify.ai.providers import RoleClient, directory_scope, directory_local_only
from searchify.core.file_registry import FileRegistry
from searchify.core.scanner import DirectoryRules


class AIPolicyTests(unittest.TestCase):
    def test_defaults_invalid_configuration_and_unknown_roles(self):
        self.assertFalse(AIConfig().validate().cloud_enabled)
        for config in (AIConfig(summary_provider='other'), AIConfig(summary_provider='openai'),
                       AIConfig(embedding_provider='openai'), AIConfig(cloud_enabled='true')):
            with self.assertRaises(AIPolicyError):
                config.validate()
        with self.assertRaises(AIPolicyError):
            RoleClient('query-planning')

    def test_cloud_requires_registered_scope_and_local_only_wins(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            registry = FileRegistry(root / 'index.db')
            source = root / 'source'; source.mkdir()
            registry.register(source, DirectoryRules(ai='local-only'))
            client = RoleClient('summarization', AIConfig(True, 'openai'))
            with self.assertRaises(AIPolicyError):
                client.post('/api/generate', {})
            with patch.object(client.local, 'post', return_value={'local': True}) as local:
                with directory_scope(registry, source / 'file.txt'):
                    self.assertEqual(client.post('/api/generate', {}), {'local': True})
                local.assert_called_once()
            self.assertTrue(directory_local_only(registry, root / 'unregistered.txt'))
            child = source / 'nested'; child.mkdir()
            registry.register(child)
            self.assertTrue(directory_local_only(registry, child / 'file.txt'))

    def test_concurrent_scopes_cannot_share_cloud_authorization(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve(); registry = FileRegistry(root/'index.db')
            private = root/'private'; private.mkdir()
            shared = root/'shared'; shared.mkdir()
            registry.register(private, DirectoryRules(ai='local-only'))
            registry.register(shared)
            client = RoleClient('summarization', AIConfig(True, 'openai'))
            barrier = threading.Barrier(2)
            def choose(path):
                with directory_scope(registry, path):
                    barrier.wait(timeout=5)
                    return client.model_name
            with ThreadPoolExecutor(max_workers=2) as pool:
                jobs = [pool.submit(choose, path) for path in (private/'a.txt', shared/'b.txt')]
                local, cloud = [job.result(timeout=10) for job in jobs]
            self.assertFalse(local.startswith('openai:'))
            self.assertTrue(cloud.startswith('openai:'))
            with self.assertRaises(AIPolicyError):
                client.post('/api/generate', {})
