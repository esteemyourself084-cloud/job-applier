"""Minimal Claude API client (no SDK needed) + a fake for tests."""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Callable

API_URL = "https://api.anthropic.com/v1/messages"


class LLMError(RuntimeError):
    pass


def extract_json(text: str) -> Any:
    """Pull the first JSON object/array out of a model reply."""
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        pass
    dec = json.JSONDecoder()
    for i, ch in enumerate(t):
        if ch in "{[":
            try:
                return dec.raw_decode(t[i:])[0]
            except json.JSONDecodeError:
                continue
    raise LLMError("Model did not return valid JSON")


class LLM:
    def __init__(self, model: str = "claude-sonnet-5-5", api_key: str | None = None,
                 max_tokens: int = 4096, session=None):
        self.model = model
        self.api_key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        self.max_tokens = max_tokens
        if session is None:
            import requests
            session = requests.Session()
        self.session = session

    def text(self, system: str, user: str, max_tokens: int | None = None) -> str:
        if not self.api_key:
            raise LLMError("ANTHROPIC_API_KEY is not set")
        body = {"model": self.model, "max_tokens": max_tokens or self.max_tokens,
                "system": system, "messages": [{"role": "user", "content": user}]}
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01",
                   "content-type": "application/json"}
        for attempt in range(5):
            r = self.session.post(API_URL, headers=headers, json=body, timeout=180)
            if r.status_code in (429, 500, 502, 503, 529):
                time.sleep(min(60, 4 * 2 ** attempt))
                continue
            if r.status_code >= 400:
                raise LLMError(f"Claude API error {r.status_code}: {r.text[:500]}")
            data = r.json()
            return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        raise LLMError("Claude API kept failing (rate limited / overloaded)")

    def json(self, system: str, user: str, max_tokens: int | None = None) -> Any:
        out = self.text(system + "\n\nRespond with a single valid JSON value and nothing else.", user, max_tokens)
        try:
            return extract_json(out)
        except LLMError:
            out = self.text(system, user + "\n\nYour previous reply was not valid JSON. Reply with JSON only.",
                            max_tokens)
            return extract_json(out)


class FakeLLM:
    """For tests/dry runs: `handler(system, user) -> str | dict`."""

    def __init__(self, handler: Callable[[str, str], Any]):
        self.handler = handler
        self.calls: list[tuple[str, str]] = []

    def text(self, system, user, max_tokens=None) -> str:
        self.calls.append((system, user))
        r = self.handler(system, user)
        return r if isinstance(r, str) else json.dumps(r)

    def json(self, system, user, max_tokens=None):
        return extract_json(self.text(system, user))
