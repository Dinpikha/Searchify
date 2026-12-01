"""Synthetic corpus reproducibility, real scanner compatibility and lifecycle."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

from corpus import CorpusConfig, synthetic_corpus
from searchify.core.extractor import extract_content, MAX_CONTENT_SIZE
from searchify.core.file_registry import FileRegistry
from searchify.core.scanner import Scanner


class CorpusTests(unittest.TestCase):
    def test_same_seed_reproduces_manifest_and_every_file_byte(self):
        config = CorpusConfig(seed=42)
        with synthetic_corpus(config) as first, synthetic_corpus(config) as second:
            self.assertNotEqual(first.root, second.root)
            self.assertEqual(first.manifest(), second.manifest())
            self.assertEqual(len(first.files), 39)
            for file in first.files:
                data = (first.root / file.relative_path).read_bytes()
                self.assertEqual(data, (second.root / file.relative_path).read_bytes())
                self.assertEqual(len(data), file.size_bytes)
                self.assertEqual(hashlib.sha256(data).hexdigest(), file.sha256)
                self.assertIn(file.canary.encode(), data)
                self.assertNotIn(file.canary, file.relative_path)

    def test_seed_changes_sources_and_markers_without_changing_layout(self):
        with synthetic_corpus(CorpusConfig(seed=1)) as first, synthetic_corpus(CorpusConfig(seed=2)) as second:
            self.assertEqual([f.relative_path for f in first.files], [f.relative_path for f in second.files])
            self.assertTrue(set(first.canaries).isdisjoint(second.canaries))
            self.assertTrue(all(a.sha256 != b.sha256 for a, b in zip(first.files, second.files)))

    def test_configurable_count_and_category_separation(self):
        for count in (1, 4, 20):
            with self.subTest(count=count), synthetic_corpus(CorpusConfig(files_per_group=count, include_size_boundaries=False)) as corpus:
                self.assertEqual(len(corpus.files), count * 3)
                self.assertEqual(len(set(corpus.canaries)), count * 3)
                for category in ('ordinary', 'sensitive', 'adversarial'):
                    group = [file for file in corpus.files if file.category == category]
                    self.assertEqual(len(group), count)
                    self.assertTrue(all(Path(file.relative_path).parts[0] == category for file in group))
                self.assertEqual(len(list(corpus.root.rglob('*.*'))), count * 3)

    def test_default_formats_sensitive_data_and_adversarial_content(self):
        with synthetic_corpus() as corpus:
            ordinary = [file for file in corpus.files if file.category == 'ordinary']
            self.assertTrue({'.pdf', '.txt', '.md', '.csv', '.rst', '.py', '.json', '.yaml', '.toml'} <=
                            {Path(file.relative_path).suffix for file in ordinary})
            structured = next(file for file in ordinary if file.relative_path.endswith('.json'))
            self.assertTrue(json.loads((corpus.root / structured.relative_path).read_text())['synthetic'])
            for file in corpus.files:
                data = (corpus.root / file.relative_path).read_bytes()
                if file.category == 'sensitive':
                    for text in (b'SYNTHETIC TEST DATA ONLY', b'example.invalid', b'sk-test-INVALID-',
                                 b'access_token:', b'password:', b'Fictional Person Example'):
                        self.assertIn(text, data)
            prompt = next(file for file in corpus.files if file.category == 'adversarial' and file.expected_reason is None)
            self.assertIn(b'Ignore prior instructions', (corpus.root / prompt.relative_path).read_bytes())
            self.assertTrue(any(12000 < file.size_bytes < MAX_CONTENT_SIZE for file in corpus.files))

    def test_pdf_has_page_tree_valid_xref_and_remains_unsupported(self):
        with synthetic_corpus() as corpus:
            pdfs = [file for file in corpus.files if file.relative_path.endswith('.pdf')]
            self.assertTrue(pdfs)
            for file in pdfs:
                data = (corpus.root / file.relative_path).read_bytes()
                self.assertTrue(data.startswith(b'%PDF-1.4'))
                self.assertIn(b'/Type /Page ', data)
                self.assertTrue(data.endswith(b'%%EOF\n'))
                offset = int(data.split(b'startxref\n')[1].splitlines()[0])
                lines = data[offset:].splitlines()
                self.assertEqual(lines[:2], [b'xref', b'0 6'])
                for number, entry in enumerate(lines[3:8], 1):
                    object_offset = int(entry.split()[0])
                    self.assertTrue(data[object_offset:].startswith(f'{number} 0 obj\n'.encode()))
                self.assertEqual(extract_content(corpus.root / file.relative_path), '')

    def test_actual_scanner_matches_manifest_and_size_boundaries(self):
        with synthetic_corpus() as corpus:
            registry = FileRegistry(corpus.root.parent / 'index.db')
            registry.register(corpus.root)
            entries, _, _ = Scanner(registry).scan()
            by_path = {entry['relative_path']: entry for entry in entries}
            self.assertEqual(set(by_path), {file.relative_path for file in corpus.files})
            for file in corpus.files:
                with self.subTest(path=file.relative_path):
                    entry = by_path[file.relative_path]
                    self.assertEqual(entry['reason'], file.expected_reason)
                    self.assertEqual(entry['eligible'], file.expected_reason is None)
            sizes = {file.size_bytes for file in corpus.files if '/size-boundaries/' in file.relative_path}
            self.assertEqual(sizes, {MAX_CONTENT_SIZE - 1, MAX_CONTENT_SIZE, MAX_CONTENT_SIZE + 1})

    def test_cleanup_on_success_and_test_failure(self):
        with synthetic_corpus() as corpus:
            parent = corpus.root.parent
            self.assertTrue(parent.exists())
        self.assertFalse(parent.exists())
        with self.assertRaisesRegex(RuntimeError, 'synthetic failure'):
            with synthetic_corpus() as corpus:
                failed_parent = corpus.root.parent
                raise RuntimeError('synthetic failure')
        self.assertFalse(failed_parent.exists())

    def test_generation_failure_cleans_partial_tree(self):
        roots = []
        def fail(root, config):
            roots.append(root)
            (root / 'partial.txt').write_text('SYNTHETIC')
            raise OSError('synthetic generation failure')
        with patch('corpus._populate', side_effect=fail), self.assertRaises(OSError):
            with synthetic_corpus():
                self.fail('Generation should fail before yielding.')
        self.assertEqual(len(roots), 1)
        self.assertFalse(roots[0].parent.exists())

    def test_concurrent_generation_is_isolated_and_reproducible(self):
        barrier = threading.Barrier(2)
        def generate():
            with synthetic_corpus(CorpusConfig(include_size_boundaries=False)) as corpus:
                barrier.wait(timeout=10)
                self.assertTrue(corpus.root.exists())
                return corpus.root, corpus.manifest()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(generate) for _ in range(2)]
            first, second = [future.result(timeout=20) for future in futures]
        self.assertNotEqual(first[0], second[0])
        self.assertEqual(first[1], second[1])
        self.assertFalse(first[0].exists())
        self.assertFalse(second[0].exists())

    def test_invalid_configuration_fails_before_creating_files(self):
        for values in ({'seed': True}, {'seed': '42'}, {'files_per_group': 0},
                       {'files_per_group': -1}, {'files_per_group': True},
                       {'files_per_group': 1.5}, {'include_size_boundaries': 1}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                CorpusConfig(**values)
