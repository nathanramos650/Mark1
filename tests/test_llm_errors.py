"""Mensagens de erro e retry para limites de uso (HTTP 429), como no OpenRouter."""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from jarvis.core import llm  # noqa: E402


def response(status: int, body: dict | None = None, headers: dict | None = None,
             url: str = "https://openrouter.ai/api/v1/chat/completions") -> MagicMock:
    r = MagicMock()
    r.status_code = status
    r.headers = headers or {}
    r.url = url
    r.json.return_value = body if body is not None else {}
    r.text = "x"
    return r


UPSTREAM_429 = {
    "error": {
        "message": "Provider returned error",
        "code": 429,
        "metadata": {"raw": "meta-llama/x:free is temporarily rate-limited upstream", "provider_name": "Venice"},
    }
}


class TestErrorText(unittest.TestCase):
    def test_openrouter_upstream_details_are_not_lost(self) -> None:
        text = llm._error_text(response(429, UPSTREAM_429))
        self.assertIn("Venice", text)
        self.assertIn("rate-limited upstream", text)
        self.assertIn(":free", text)  # dica do limite dos modelos grátis

    def test_reset_header_becomes_human_wait(self) -> None:
        reset_ms = (time.time() + 3 * 3600) * 1000
        text = llm._error_text(response(429, {"error": {"message": "Rate limit exceeded: free-models-per-day"}},
                                        headers={"X-RateLimit-Reset": str(int(reset_ms))}))
        self.assertIn("horas", text)

    def test_other_providers_do_not_get_openrouter_tip(self) -> None:
        text = llm._error_text(response(429, {"error": {"message": "slow down"}}, url="https://api.groq.com/x"))
        self.assertNotIn(":free", text)

    def test_plain_errors_unchanged(self) -> None:
        text = llm._error_text(response(401, {"error": {"message": "invalid key"}}))
        self.assertEqual(text, "HTTP 401: invalid key")


class TestRetryPolicy(unittest.TestCase):
    def test_daily_limit_is_not_retried(self) -> None:
        reset_ms = (time.time() + 6 * 3600) * 1000
        r = response(429, UPSTREAM_429, headers={"X-RateLimit-Reset": str(int(reset_ms))})
        with patch.object(llm.requests, "post", return_value=r) as post, patch.object(llm.time, "sleep") as sleep:
            with self.assertRaises(llm.LLMError):
                llm._post("https://openrouter.ai/api/v1/chat/completions", {}, {})
        self.assertEqual(post.call_count, 1)
        sleep.assert_not_called()

    def test_short_wait_is_retried_once_it_clears(self) -> None:
        sequence = [response(429, UPSTREAM_429, headers={"Retry-After": "2"}),
                    response(200, {"choices": []})]
        with patch.object(llm.requests, "post", side_effect=sequence) as post, patch.object(llm.time, "sleep"):
            data = llm._post("https://openrouter.ai/api/v1/chat/completions", {}, {})
        self.assertEqual(data, {"choices": []})
        self.assertEqual(post.call_count, 2)


if __name__ == "__main__":
    unittest.main()
