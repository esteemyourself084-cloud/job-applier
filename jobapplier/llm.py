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


class OllamaLLM:
    """Local model via Ollama (https://ollama.com): free, runs on your own computer.
    Same .text() / .json() interface as LLM."""

    def __init__(self, model: str = "gemma4:12b", url: str = "http://localhost:11434",
                 num_ctx: int = 16384, max_tokens: int = 4096, temperature: float = 0.3, session=None,
                 think: bool = False):
        self.model, self.url, self.think = model, url.rstrip("/"), think
        self.num_ctx, self.max_tokens, self.temperature = num_ctx, max_tokens, temperature
        if session is None:
            import requests
            session = requests.Session()
            session.trust_env = False  # localhost: never go through a proxy
        self.session = session

    def _chat(self, system: str, user: str, max_tokens: int | None, as_json: bool) -> str:
        body = {"model": self.model, "stream": False,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "options": {"num_ctx": self.num_ctx, "num_predict": max_tokens or self.max_tokens,
                            "temperature": self.temperature}}
        if as_json:
            body["format"] = "json"
        if self.think is not None:
            body["think"] = self.think  # thinking models (Gemma 4, Qwen 3.x): off = faster, clean JSON
        try:
            r = self.session.post(f"{self.url}/api/chat", json=body, timeout=1800)
            if r.status_code == 400 and "think" in r.text.lower():  # model/older Ollama without thinking
                body.pop("think", None)
                self.think = None
                r = self.session.post(f"{self.url}/api/chat", json=body, timeout=1800)
        except Exception as e:
            raise LLMError(f"Can't reach Ollama at {self.url} - is it running? (`ollama serve`) [{e}]")
        if r.status_code == 404 and "not found" in r.text.lower():
            raise LLMError(f"Ollama model '{self.model}' isn't downloaded. Run: ollama pull {self.model}")
        if r.status_code >= 400:
            raise LLMError(f"Ollama error {r.status_code}: {r.text[:300]}")
        text = (r.json().get("message") or {}).get("content", "")
        return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()

    def text(self, system: str, user: str, max_tokens: int | None = None) -> str:
        return self._chat(system, user, max_tokens, as_json=False)

    def json(self, system: str, user: str, max_tokens: int | None = None) -> Any:
        sys2 = system + "\n\nRespond with a single valid JSON value and nothing else."
        try:
            return extract_json(self._chat(sys2, user, max_tokens, as_json=True))
        except LLMError as e:
            if "Ollama" in str(e):
                raise
            return extract_json(self._chat(sys2, user + "\n\nReply with valid JSON only.", max_tokens, as_json=True))

    def models(self) -> list[str]:
        r = self.session.get(f"{self.url}/api/tags", timeout=10)
        return [m.get("name", "") for m in r.json().get("models", [])]


def make_llm(cfg):
    """Pick the model backend from config [llm] provider = "ollama" | "anthropic"."""
    provider = (cfg.get("llm.provider") or "anthropic").lower()
    if provider == "ollama":
        return OllamaLLM(model=cfg.get("llm.model") or "gemma4:12b", think=bool(cfg.get("llm.think", False)),
                         url=cfg.get("llm.ollama_url") or "http://localhost:11434",
                         num_ctx=int(cfg.get("llm.num_ctx") or 16384),
                         max_tokens=int(cfg.get("llm.max_tokens") or 4096))
    return LLM(cfg.get("llm.model") or "claude-sonnet-5-5", max_tokens=int(cfg.get("llm.max_tokens") or 4096))
