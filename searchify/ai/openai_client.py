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
    def __init__(self, http_status=None):
        super().__init__("Cloud AI request failed; provider details redacted.")
        self.http_status = http_status


class OpenAIClient:
    def __init__(self, model: str):
        self.model = model
        self.opener = build_opener(ProxyHandler({}), _NoRedirects())

    def generate(self, payload: dict, authorize) -> dict:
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
