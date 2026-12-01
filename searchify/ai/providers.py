"""Central provider boundary and fail-closed directory authorization.

The scope callback is re-read before *each* model request, including chunks and
merges. Query embeddings always remain local. No cloud fallback exists.
"""

from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Protocol

from searchify.ai.ollama_client import OllamaClient
from searchify.config.ai_policy import AIConfig, AIPolicyError
from searchify.config.settings import settings


class ModelClient(Protocol):
    def post(self, endpoint: str, payload: dict) -> dict: ...
    def check_available(self) -> None: ...


_local_only = ContextVar("searchify_local_only", default=None)
_pinned = ContextVar("searchify_pinned_provider", default=None)
_force_local = ContextVar("searchify_force_local_ai", default=False)


@contextmanager
def local_ai_only():
    """Trusted assistant boundary: inherited cloud opt-in cannot enable AI egress."""
    token = _force_local.set(True)
    pin = _pinned.set({})
    try:
        yield
    finally:
        _pinned.reset(pin)
        _force_local.reset(token)


def directory_local_only(registry, path) -> bool:
    path = Path(path).absolute()
    directories = [
        d for d in registry.directories() if path.is_relative_to(Path(d["path"]))
    ]
    if not directories:
        return True  # Unknown/unregistered sources cannot authorize cloud transmission.
    return any(registry.rules(d["id"]).ai == "local-only" for d in directories)


@contextmanager
def directory_scope(registry, path):
    token = _local_only.set(
        lambda: directory_local_only(registry, path() if callable(path) else path)
    )
    pin = _pinned.set({})
    try:
        yield
    finally:
        _local_only.reset(token)
        _pinned.reset(pin)


def summary_identity(registry, path, config=None):
    config = config or AIConfig.from_settings(settings)
    if (
        not _force_local.get()
        and config.summary_provider == "openai"
        and not directory_local_only(registry, path)
    ):
        return "openai:" + config.cloud_summary_model
    return settings.SUMMARY_MODEL


class RoleClient:
    def __init__(self, role: str, config=None):
        if role not in ("summarization", "embeddings", "command-planning"):
            raise AIPolicyError("AI role is not implemented.")
        self.role = role
        self.config = (config or AIConfig.from_settings(settings)).validate()
        if role == "command-planning" and (
            not isinstance(settings.COMMAND_MODEL, str)
            or not settings.COMMAND_MODEL.strip()
        ):
            raise AIPolicyError("Command planning model is missing.")
        self.local = (
            OllamaClient(timeout=60, retries=0)
            if role == "command-planning"
            else OllamaClient()
        )
        self.host = self.local.host

    def _cloud(self):
        self.config.validate()
        if _force_local.get():
            return False
        selected = (
            self.role == "summarization" and self.config.summary_provider == "openai"
        )
        restriction = _local_only.get()
        if selected and restriction is None:
            raise AIPolicyError(
                "Cloud summarization requires verified directory policy."
            )
        cloud = selected and not restriction()
        pinned = _pinned.get()
        if pinned is not None and self.role in pinned and pinned[self.role] != cloud:
            raise AIPolicyError(
                "Directory AI policy changed during processing; retry required."
            )
        return cloud

    @property
    def model_name(self):
        if self._cloud():
            return "openai:" + self.config.cloud_summary_model
        if self.role == "command-planning":
            return settings.COMMAND_MODEL
        return (
            settings.SUMMARY_MODEL
            if self.role == "summarization"
            else settings.EMBEDDING_MODEL
        )

    def check_available(self):
        # Preflight checks local inference only; no cloud credential/network access.
        self.local.check_available()

    def post(self, endpoint, payload):
        cloud = self._cloud()
        pinned = _pinned.get()
        if pinned is not None:
            pinned[self.role] = cloud
        if cloud:
            if endpoint != "/api/generate":
                raise AIPolicyError("Cloud provider does not support this AI role.")
            from searchify.ai.openai_client import OpenAIClient

            def authorize():
                if not self._cloud():
                    raise AIPolicyError(
                        "Directory AI policy changed before transmission."
                    )

            return OpenAIClient(self.config.cloud_summary_model).generate(
                payload, authorize
            )
        return self.local.post(endpoint, payload)
