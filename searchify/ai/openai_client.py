"""One opt-in cloud summarization adapter; no SDK, redirects, proxies or fallback.

Contract: https://developers.openai.com/api/reference/resources/chat
Credentials are read only when an authorized request is about to be sent.
"""

import json
import os
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from searchify.ai.ollama_client import _NoRedirects
from searchify.config.ai_policy import AIPolicyError


class CloudAIError(RuntimeError):
    """Expose only HTTP status and fixed diagnostic text, never provider bodies."""

    def __init__(self, http_status=None):
        super().__init__("Cloud AI request failed; provider details redacted.")
        self.http_status = http_status


class OpenAIClient:
    """Adapt an explicitly authorized summary request to the fixed cloud endpoint.

    Proxy inheritance and redirects are disabled to avoid routing source text
    through an unintended endpoint. This adapter adds no retries or fallback.
    """

    def __init__(self, model: str):
        self.model = model
        self.opener = build_opener(ProxyHandler({}), _NoRedirects())

    def generate(self, payload: dict, authorize) -> dict:
        """Send a nonstreaming summary request after checking current directory policy.

        Args:
            payload: Existing summarizer system/prompt/options dictionary.
            authorize: Zero-argument policy callback that raises if access is denied.

        Returns:
            Ollama-compatible completed response dictionary containing summary text.

        Authorization runs before credential access and again after serialization,
        immediately before transmission. Credentials exist transiently in the HTTP
        request; deleting a local variable is not secure erasure. HTTP/body failures
        are replaced with CloudAIError; policy errors propagate without fallback.
        """
        authorize()
        key = os.environ.get("SEARCHIFY_OPENAI_API_KEY", "")
        if not key:
            raise AIPolicyError("Cloud AI credential is missing.")
        request = Request(
            "https://api.openai.com/v1/chat/completions",
            data=json.dumps(
                {
                    "model": self.model,
                    "store": False,
                    "stream": False,
                    "messages": [
                        {"role": "system", "content": payload["system"]},
                        {"role": "user", "content": payload["prompt"]},
                    ],
                    "temperature": 0,
                    "max_completion_tokens": payload["options"]["num_predict"],
                }
            ).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + key,
            },
            method="POST",
        )
        del key
        try:
            authorize()  # Last boundary, after serialization and before transmission.
            with self.opener.open(request, timeout=180) as response:
                data = json.load(response)
            choice = data["choices"][0]
            summary = choice["message"]["content"]
            if (
                not isinstance(summary, str)
                or not summary.strip()
                or choice["finish_reason"] != "stop"
            ):
                raise ValueError
            return {"response": summary, "done": True, "done_reason": "stop"}
        except AIPolicyError:
            raise
        except HTTPError as error:
            status = error.code
            error.close()
            raise CloudAIError(status) from None
        except Exception:  # noqa: BLE001 - Boundary failure must be redacted and fail closed.
            raise CloudAIError() from None
