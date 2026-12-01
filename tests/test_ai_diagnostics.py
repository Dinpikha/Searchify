"""Role diagnostics remain read-only, explicit and free of raw configuration."""
from contextlib import redirect_stdout
from dataclasses import replace
import io
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from searchify.config.settings import settings
from searchify.services.health_service import HealthService
from searchify.cli.ai_policy import render
from searchify.core.file_registry import FileRegistry
from searchify.core.scanner import DirectoryRules


class AIDiagnosticsTests(unittest.TestCase):
    def test_local_cloud_and_invalid_role_tables_never_print_sensitive_values(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve(); registry = FileRegistry(root/'index.db')
            registry.register(root, DirectoryRules(ai='local-only'))
            before = registry.path.read_bytes()
            for config, expected in (
                (replace(settings, CLOUD_AI_ENABLED='false'), 'disabled'),
                (replace(settings, CLOUD_AI_ENABLED='true', SUMMARY_PROVIDER='openai'), 'enabled'),
                (replace(settings, CLOUD_AI_ENABLED='false', SUMMARY_PROVIDER='SYNTHETIC_SECRET'), 'blocked'),
            ):
                with self.subTest(expected=expected), patch('searchify.services.health_service.request_json', side_effect=AssertionError('network')):
                    snapshot = HealthService(registry.path, root/'reports', config).snapshot(offline=True)
                    self.assertIn(expected, snapshot['ai_policy']['cloud_access'])
                    output = io.StringIO()
                    with redirect_stdout(output):
                        render(snapshot)
                    text = output.getvalue()
                    for required in ('Query planning', 'Dev-time agents', 'Not implemented', 'local-only'):
                        self.assertIn(required, text)
                    self.assertNotIn('SYNTHETIC_SECRET', text)
                    if expected == 'blocked':
                        self.assertTrue(snapshot['errors'])
            self.assertEqual(registry.path.read_bytes(), before)
