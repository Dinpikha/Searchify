"""Tests for the structured, registered-root web search adapter."""

import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from searchify.core.file_registry import FileRegistry
from searchify.indexer import index_directory
from searchify.services.web_search import search_workspace
from searchify.web_api import app


class WebSearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        self.root = base / "workspace"
        self.root.mkdir()
        (self.root / "face_model.py").write_text("# metadata indexed by the test\n", encoding="utf-8")
        (self.root / "readme.md").write_text("# unrelated file\n", encoding="utf-8")
        self.registry = FileRegistry(base / "index.sqlite")
        self.root_id = self.registry.register(self.root)
        with self.registry.connection(True) as connection:
            index_directory(connection, self.root_id, self.root)

    def tearDown(self):
        self.temp.cleanup()

    def test_lexical_search_returns_registered_metadata_only(self):
        response = search_workspace("face model", registry=self.registry)
        self.assertEqual(response["total"], 1)
        result = response["results"][0]
        self.assertEqual(result["name"], "face_model.py")
        self.assertEqual(result["root_id"], self.root_id)
        self.assertIsNone(result["summary"])
        self.assertIsNone(result["relevance"])

    def test_extension_and_directory_filters_combine(self):
        response = search_workspace(
            "face", registry=self.registry, extension=".py", root_id=self.root_id
        )
        self.assertEqual([row["extension"] for row in response["results"]], [".py"])
        self.assertEqual(
            search_workspace("face", registry=self.registry, extension=".pdf")["total"], 0
        )

    def test_no_results_and_invalid_query(self):
        self.assertEqual(search_workspace("not-present", registry=self.registry)["total"], 0)
        for query in ("", "  ", "!@#"):
            with self.subTest(query=query), self.assertRaises(ValueError):
                search_workspace(query, registry=self.registry)

    def test_semantic_delegates_then_checks_local_candidate_policy(self):
        result_path = str((self.root / "face_model.py").resolve())

        class Semantic:
            def search(self, query, limit):
                self.call = (query, limit)
                return [{"path": result_path, "summary": "A face recognition model.", "similarity": 0.82}]

        semantic = Semantic()
        response = search_workspace("face recognition", mode="semantic", registry=self.registry, semantic_service=semantic)
        self.assertEqual(semantic.call[0], "face recognition")
        self.assertEqual(response["results"][0]["summary"], "A face recognition model.")
        self.assertEqual(response["results"][0]["relevance"], 0.82)

    def test_semantic_candidate_changed_after_indexing_is_hidden(self):
        result_path = str((self.root / "face_model.py").resolve())
        (self.root / "face_model.py").write_text("changed after indexing", encoding="utf-8")

        class Semantic:
            def search(self, query, limit):
                return [{"path": result_path, "summary": "Old summary", "similarity": 0.9}]

        response = search_workspace("face recognition", mode="semantic", registry=self.registry, semantic_service=Semantic())
        self.assertEqual(response["total"], 0)


class WebSearchApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_search_endpoint_returns_typed_service_result(self):
        expected = {"mode": "lexical", "query": "invoice", "total": 0, "results": []}
        with patch("searchify.web_api.search_workspace", return_value=expected) as search:
            response = self.client.get("/api/v1/search", params={"q": "invoice", "mode": "lexical"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), expected)
        self.assertEqual(search.call_args.kwargs["mode"], "lexical")

    def test_invalid_mode_is_rejected_by_request_validation(self):
        response = self.client.get("/api/v1/search", params={"q": "invoice", "mode": "hybrid"})
        self.assertEqual(response.status_code, 422)

    def test_provider_failure_is_sanitized(self):
        with patch("searchify.web_api.search_workspace", side_effect=RuntimeError("secret-token")):
            response = self.client.get("/api/v1/search", params={"q": "invoice", "mode": "semantic"})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("secret-token", response.text)

    def test_open_route_refuses_files_outside_the_index(self):
        response = self.client.post("/api/v1/open", json={"path": "/private/unregistered.txt"})
        self.assertIn(response.status_code, {404, 422})
        self.assertNotIn("/private/unregistered.txt", response.text)

    def test_open_route_rechecks_indexed_file_before_os_open(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            root = base / "registered"
            root.mkdir()
            file_path = root / "note.txt"
            file_path.write_text("content", encoding="utf-8")
            registry = FileRegistry(base / "index.sqlite")
            root_id = registry.register(root)
            with registry.connection(True) as connection:
                index_directory(connection, root_id, root)
            with patch("searchify.web_api.settings", SimpleNamespace(LOCAL_DB_PATH=registry.path)), patch("searchify.web_api.subprocess.Popen") as opener:
                response = self.client.post("/api/v1/open", json={"path": str(file_path.resolve())})
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()["opened"])
            opener.assert_called_once()


if __name__ == "__main__":
    unittest.main()
