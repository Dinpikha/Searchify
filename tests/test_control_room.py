"""AI Control Room projection tests: status must follow diagnostic evidence."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from searchify.services.control_room import build_control_room
from searchify.web_api import app


def diagnostic(ollama="available", supabase="available", installed=True):
    return {
        "timestamp": "2026-12-21T10:00:00+00:00",
        "local_database": "available",
        "ai_policy": {
            "global_policy": "local-only / fail closed",
            "roles": [
                ["Summarization", "Ollama", "Local", ollama],
                ["Embeddings / query embeddings", "Ollama", "Local", ollama],
                ["Intent routing", "Ollama", "Local only", ollama],
            ],
        },
        "providers": {
            "ollama": {
                "status": ollama,
                "summary_model_installed": installed if ollama == "available" else None,
                "embedding_model_installed": installed if ollama == "available" else None,
                "router_model_installed": installed if ollama == "available" else None,
                "command_model_installed": installed if ollama == "available" else None,
                "available_models": ["qwen2.5-coder:7b", "embeddinggemma-2:270m"] if ollama == "available" else [],
            },
            "supabase": {"status": supabase},
        },
        "last_sync": "2026-12-20T09:00:00+00:00",
        "last_successful_sync": None,
        "workspace": {"total_discovered": None},
        "statuses": {"processing": 0},
        "indexed_files": 8,
    }


def config(reports):
    from searchify.config.settings import settings

    return SimpleNamespace(
        SUMMARY_MODEL=settings.SUMMARY_MODEL,
        CLOUD_SUMMARY_MODEL=settings.CLOUD_SUMMARY_MODEL,
        EMBEDDING_MODEL=settings.EMBEDDING_MODEL,
        ROUTER_MODEL=settings.ROUTER_MODEL,
        COMMAND_MODEL=settings.COMMAND_MODEL,
        EMBEDDING_DIMENSIONS=settings.EMBEDDING_DIMENSIONS,
        OLLAMA_HOST=settings.OLLAMA_HOST,
        REPORTS_DIR=reports,
    )


class ControlRoomProjectionTests(unittest.TestCase):
    def test_offline_ollama_never_marks_configured_models_online(self):
        with tempfile.TemporaryDirectory() as temporary:
            result = build_control_room(diagnostic(ollama="unavailable"), config(temporary))
        self.assertEqual(result["runtime"]["state"], "offline")
        self.assertTrue(all(model["state"] == "offline" for model in result["models"]))
        self.assertEqual(result["runtime"]["available_models"], [])

    def test_api_reachability_does_not_claim_vector_rpc_or_schema_is_verified(self):
        with tempfile.TemporaryDirectory() as temporary:
            result = build_control_room(diagnostic(), config(temporary))
        self.assertEqual(result["vector_store"]["state"], "degraded")
        self.assertFalse(result["vector_store"]["schema_live_verified"])
        self.assertFalse(result["vector_store"]["extension_live_verified"])
        self.assertEqual(result["pipeline"][-1]["health"], "unknown")

    def test_saved_reports_supply_real_aggregates_without_file_names(self):
        with tempfile.TemporaryDirectory() as temporary:
            report_dir = Path(temporary)
            report = {
                "run_id": "private-name-token",
                "started_at": "2026-12-20T08:00:00+00:00",
                "finished_at": "2026-12-20T08:00:03+00:00",
                "duration_seconds": 3.0,
                "counts": {"total": 1, "completed": 1, "failed": 0, "stale": 0, "skipped": 0},
                "processing": {"summary_generated": 1, "summary_reused": 0, "embedding_generated": 1, "embedding_reused": 0},
                "outcomes": [{"filename": "private-name.txt", "error": None}],
                "run_errors": [],
            }
            (report_dir / "sync-test.json").write_text(json.dumps(report), encoding="utf-8")
            result = build_control_room(diagnostic(), config(report_dir))
        self.assertEqual(result["activity"][0]["summaries_generated"], 1)
        self.assertEqual(result["activity"][0]["embeddings_generated"], 1)
        self.assertNotIn("private-name.txt", json.dumps(result))
        self.assertNotIn("private-name-token", json.dumps(result))

    def test_model_names_that_look_like_secrets_are_withheld(self):
        sample = diagnostic()
        sample["providers"]["ollama"]["available_models"] = ["sk-secret-token-value"]
        with tempfile.TemporaryDirectory() as temporary:
            result = build_control_room(sample, config(temporary))
        self.assertNotIn("sk-secret-token-value", json.dumps(result))

    def test_endpoint_returns_only_projected_diagnostic_fields(self):
        with patch("searchify.web_api.HealthService.snapshot", return_value=diagnostic()):
            response = TestClient(app).get("/api/v1/ai/control-room")
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["models"][0]["role"], "summarization")
        self.assertNotIn("authentication", payload)
        self.assertNotIn("directories", payload)

    def test_endpoint_returns_sanitized_error_when_diagnostics_fail(self):
        with patch("searchify.web_api.HealthService.snapshot", side_effect=RuntimeError("sensitive details")):
            response = TestClient(app).get("/api/v1/ai/control-room")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"detail": "AI diagnostics are temporarily unavailable."})


if __name__ == "__main__":
    unittest.main()
