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
    """Define the transport interface accepted by summarizers and embedders.

    Implementations return decoded provider dictionaries or raise on failure.
    Selection, directory authorization and retry policy belong to the concrete
    provider boundary, not this protocol.
    """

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
    """Return whether any registered ancestor forbids cloud AI for this path.

    Args:
        registry: FileRegistry supplying current registrations and rules.
        path: Absolute or cwd-relative source path to authorize.

    Returns:
        True for unknown sources or any matching local-only ancestor. Nested
        inherit settings cannot relax an ancestor restriction. This checks AI
        transmission policy, not whether Supabase metadata sync is enabled.
    """
    path = Path(path).absolute()
    directories = [
        d for d in registry.directories() if path.is_relative_to(Path(d["path"]))
    ]
    if not directories:
        return True  # Unknown/unregistered sources cannot authorize cloud transmission.
    return any(registry.rules(d["id"]).ai == "local-only" for d in directories)


@contextmanager
def directory_scope(registry, path):
    """Bind a lazily rechecked directory policy to the current processing context.

    Args:
        registry: Registry reread before provider requests.
        path: Source path or zero-argument callback resolving its current path.

    Yields:
        None while per-role provider choices are pinned for this operation.
        Nested/outer context values are restored on normal exit or exceptions.
        This context is not a cross-process database lock.
    """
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
    """Return the model provenance that current directory policy would select.

    Used for reuse checks before inference. This does not authorize a later
    network request; RoleClient checks policy again at its transport boundary.
    """
    config = config or AIConfig.from_settings(settings)
    if (
        not _force_local.get()
        and config.summary_provider == "openai"
        and not directory_local_only(registry, path)
    ):
        return "openai:" + config.cloud_summary_model
    return settings.SUMMARY_MODEL


class RoleClient:
    """Route one implemented AI role through validated policy with no fallback.

    Embeddings and command planning remain local. Cloud summarization requires
    explicit opt-in plus a verified directory scope; policy changes across a
    pinned operation raise rather than silently mixing model provenance.
    """

    def __init__(self, role: str, config=None):
        """Validate role/configuration and initialize the local transport only.

        Args:
            role: summarization, embeddings or command-planning.
            config: Optional validated AIConfig; otherwise derived from settings.

        Construction performs no inference. Command planning uses a bounded timeout
        and zero transport retries so interactive failures surface promptly.
        """
        if role not in ("summarization", "embeddings", "command-planning", "routing"):
            raise AIPolicyError("AI role is not implemented.")
        self.role = role
        self.config = (config or AIConfig.from_settings(settings)).validate()
        selected_model = (
            settings.ROUTER_MODEL if role == "routing" else settings.COMMAND_MODEL
        )
        if role in ("command-planning", "routing") and (
            not isinstance(selected_model, str) or not selected_model.strip()
        ):
            raise AIPolicyError(
                "Routing model is missing."
                if role == "routing"
                else "Command planning model is missing."
            )
        self.local = (
            OllamaClient(timeout=60, retries=0)
            if role in ("command-planning", "routing")
            else OllamaClient()
        )
        self.host = self.local.host

    def _cloud(self):
        """Reevaluate cloud eligibility and reject a change to a pinned provider.

        Missing directory scope cannot authorize cloud summaries. The assistant's
        forced-local context takes precedence over global summary opt-in.
        """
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
        """Return the policy-selected model identity used to record provenance."""
        if self._cloud():
            return "openai:" + self.config.cloud_summary_model
        if self.role == "routing":
            return settings.ROUTER_MODEL
        if self.role == "command-planning":
            return settings.COMMAND_MODEL
        return (
            settings.SUMMARY_MODEL
            if self.role == "summarization"
            else settings.EMBEDDING_MODEL
        )

    def check_available(self):
        # Preflight checks local inference only; no cloud credential/network access.
        """Probe the local runtime only; this does not verify cloud readiness."""
        self.local.check_available()

    def post(self, endpoint, payload):
        """Authorize and dispatch one request without silent local/cloud fallback.

        Args:
            endpoint: Existing Ollama-style endpoint; cloud supports generate only.
            payload: Provider request dictionary, potentially containing source text.

        Returns:
            Decoded response dictionary from the selected provider.

        Pins the selected role and supplies a second authorization callback at the
        cloud transmission boundary. Provider failures propagate to the caller.
        """
        cloud = self._cloud()
        pinned = _pinned.get()
        if pinned is not None:
            pinned[self.role] = cloud
        if cloud:
            if endpoint != "/api/generate":
                raise AIPolicyError("Cloud provider does not support this AI role.")
            from searchify.ai.openai_client import OpenAIClient

            def authorize():
                """Recheck policy immediately before cloud transmission, after request preparation."""
                if not self._cloud():
                    raise AIPolicyError(
                        "Directory AI policy changed before transmission."
                    )

            return OpenAIClient(self.config.cloud_summary_model).generate(
                payload, authorize
            )
        return self.local.post(endpoint, payload)
