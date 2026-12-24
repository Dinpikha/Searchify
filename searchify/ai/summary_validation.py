"""Reject recognized source echoes and credential patterns before summary writes.

SummaryService applies these deterministic checks to new and reusable summary
text. They supplement model instructions; they are not comprehensive secret
detection. Short, transformed or paraphrased disclosures can escape the
heuristics, and legitimate long matching lines can produce false positives.
Original source text is used transiently for comparison, not persisted here.
"""

import os
import re


def validate_summary(summary, content):
    """Return the original summary if the configured heuristic checks pass.

    Args:
        summary: Generated or reused summary text to check before persistence.
        content: Extracted source text used for verbatim-line echo comparisons.

    Returns:
        The unchanged, nonblank summary string; validation does not redact it.

    Raises:
        ValueError: Empty text, a nonblank source line of at least 40 characters,
            a recognized credential/token pattern or a matching sensitive-name
            environment value of at least eight characters is detected.

    Passing these checks is not proof that all sensitive information was removed.
    """
    # Basic completeness check
    if not isinstance(summary, str) or not summary.strip():
        raise ValueError("Ollama did not return a complete summary.")

    # Detect verbatim source reproduction
    # Check if entire content or any significant line (>=40 chars) appears in summary
    if content.strip() in summary or any(
        len(line.strip()) >= 40 and line.strip() in summary
        for line in content.splitlines()
    ):
        raise ValueError("Summary reproduced original file contents.")

    # Long opaque source identifiers can be secrets even without a key label.
    # Compare exact tokens deterministically; ordinary short words remain allowed.
    source_tokens = set(re.findall(r"[A-Za-z0-9_-]{32,}", content))
    summary_tokens = re.findall(r"[A-Za-z0-9_-]{32,}", summary)
    if any(token in summary for token in source_tokens) or any(
        token in content for token in summary_tokens
    ):
        raise ValueError("Summary may contain sensitive source text.")

    # Detect credential patterns: key=value or key: value formats
    if re.search(
        r"(?i)(api[_-]?key|access[_-]?token|refresh[_-]?token|password|secret)\s*[:=]\s*\S+",
        summary,
    ) or re.search(
        # Detect common token formats: JWT (eyJ...), API keys (sk-...), Supabase secrets
        r"(?:eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+|sk-[A-Za-z0-9_-]{8,}|sb_secret_)",
        summary,
    ):
        raise ValueError("Summary may contain sensitive source text.")

    # Scan environment variables for sensitive values that might have leaked
    # Only checks vars with sensitive names (TOKEN, PASSWORD, SECRET, etc.) and length >= 8
    for key, value in os.environ.items():
        if (
            len(value) >= 8
            and re.search(
                r"(TOKEN|PASSWORD|SECRET|CREDENTIAL|API_KEY|SUPABASE_KEY)",
                key,
                re.IGNORECASE,
            )
            and value in summary
        ):
            raise ValueError("Summary may contain sensitive source text.")

    return summary
