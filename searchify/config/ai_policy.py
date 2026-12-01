"""Typed AI role configuration. Cloud AI permission is separate from storage sync."""

from dataclasses import dataclass
from typing import Literal


class AIPolicyError(ValueError):
    """Safe configuration/policy error; never includes configuration values."""


@dataclass(frozen=True)
class AIConfig:
    cloud_enabled: bool = False
    summary_provider: Literal["ollama", "openai"] = "ollama"
    cloud_summary_model: str = "gpt-4.1-mini"
    embedding_provider: Literal["ollama"] = "ollama"
    command_provider: Literal["ollama"] = "ollama"

    def validate(self):
        if type(self.cloud_enabled) is not bool:
            raise AIPolicyError("Cloud AI opt-in must be a boolean.")
        if (
            self.summary_provider not in ("ollama", "openai")
            or self.embedding_provider != "ollama"
            or self.command_provider != "ollama"
        ):
            raise AIPolicyError("Unsupported AI role provider.")
        if self.summary_provider == "openai" and not self.cloud_enabled:
            raise AIPolicyError("Cloud AI requires explicit opt-in.")
        if (
            not isinstance(self.cloud_summary_model, str)
            or not self.cloud_summary_model.strip()
        ):
            raise AIPolicyError("Cloud summarization model is missing.")
        return self

    @classmethod
    def from_settings(cls, settings):
        flag = settings.CLOUD_AI_ENABLED
        if not isinstance(flag, str) or flag.lower() not in ("true", "false"):
            raise AIPolicyError("SEARCHIFY_CLOUD_AI_ENABLED must be true or false.")
        return cls(
            flag.lower() == "true",
            settings.SUMMARY_PROVIDER,
            settings.CLOUD_SUMMARY_MODEL,
            settings.EMBEDDING_PROVIDER,
            getattr(settings, "COMMAND_PROVIDER", "ollama"),
        ).validate()
