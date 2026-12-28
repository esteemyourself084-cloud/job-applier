"""OllamaLLM against a tiny fake Ollama server."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from jobapplier.llm import LLMError, OllamaLLM, make_llm

SEEN = []


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(obj).encode())

    def do_GET(self):
        self._json(200, {"models": [{"name": "gemma4:12b"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        SEEN.append(body)
        if body["model"] == "missing":
            return self._json(404, {"error": "model 'missing' not found"})
        if body["model"] == "nothink" and "think" in body:
            return self._json(400, {"error": "\"nothink\" does not support thinking"})
        content = '<think>hmm {not json}</think>{"score": 77}' if body.get("format") == "json" else "Dear Hiring Manager"
        self._json(200, {"message": {"role": "assistant", "content": content}})


@pytest.fixture
def url():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_ollama_json_text_and_errors(url):
    SEEN.clear()
    llm = OllamaLLM("gemma4:12b", url=url, num_ctx=8192)
    assert llm.json("sys", "user") == {"score": 77}
    req = SEEN[-1]
    assert req["format"] == "json" and req["think"] is False and req["options"]["num_ctx"] == 8192
    assert req["messages"][0]["role"] == "system" and req["stream"] is False
    assert llm.text("sys", "write") == "Dear Hiring Manager"
    assert llm.models() == ["gemma4:12b"]
    with pytest.raises(LLMError, match="ollama pull missing"):
        OllamaLLM("missing", url=url).text("s", "u")
    nt = OllamaLLM("nothink", url=url)
    assert nt.text("s", "u") == "Dear Hiring Manager" and "think" not in SEEN[-1]
    with pytest.raises(LLMError, match="is it running"):
        OllamaLLM("gemma4:12b", url="http://127.0.0.1:1").text("s", "u")


def test_make_llm(workspace):
    workspace.set("llm.provider", "ollama")
    workspace.set("llm.model", "qwen3.5:9b")
    llm = make_llm(workspace)
    assert isinstance(llm, OllamaLLM) and llm.model == "qwen3.5:9b"
