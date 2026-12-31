"""Applied jobs are sent to the job tracker, and tracker problems never break applying."""
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import pytest

from jobapplier import pipeline
from jobapplier.applier import Result
from jobapplier.pipeline import App


@pytest.fixture
def tracker(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    received = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"])).decode()
            received.append({k: v[0] for k, v in parse_qs(body).items()})
            # like the real tracker: save, then redirect to the home page
            self.send_response(302)
            self.send_header("Location", "/")
            self.end_headers()

        def do_GET(self):
            self.send_response(200)
            self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/add", received
    srv.shutdown()
    srv.server_close()


def apply_with(workspace, monkeypatch, result_status):
    """Run App.apply with the browser step replaced by a fixed result."""
    class FakeApplier:
        def __init__(self, *a, **k):
            pass

        def apply(self, *a, **k):
            return Result(status=result_status)

    monkeypatch.setattr(pipeline, "Applier", FakeApplier)
    messages = []
    app = App(workspace, llm=object(), echo=messages.append)
    job = app.add_text("desc", "DevOps & Cloud Engineer", "Widgets Ltd")
    out = workspace.home / "job"
    out.mkdir()
    app.db.set(job.id, status="approved", out_dir=str(out))
    app.apply(job.id, submit=True, interactive=False)
    return app.db.get(job.id)["status"], messages


@pytest.mark.parametrize("result", ["submitted", "submitted_by_user"])
def test_applied_job_is_sent(workspace, monkeypatch, tracker, result):
    url, received = tracker
    workspace.set("tracker.url", url)
    status, messages = apply_with(workspace, monkeypatch, result)
    assert status == "applied"
    assert received == [{"company": "Widgets Ltd", "role": "DevOps & Cloud Engineer"}]
    assert any("Added to job tracker" in m for m in messages)


@pytest.mark.parametrize("result", ["prefilled", "unconfirmed", "failed"])
def test_unfinished_job_is_not_sent(workspace, monkeypatch, tracker, result):
    url, received = tracker
    workspace.set("tracker.url", url)
    apply_with(workspace, monkeypatch, result)
    assert received == []


def test_tracker_down_does_not_break_applying(workspace, monkeypatch, tracker):
    workspace.set("tracker.url", "http://127.0.0.1:1/add")
    status, messages = apply_with(workspace, monkeypatch, "submitted")
    assert status == "applied"
    assert any("Could not update the job tracker" in m for m in messages)


def test_applications_sent_while_tracker_was_off_arrive_later(workspace, monkeypatch, tracker):
    url, received = tracker
    workspace.set("tracker.url", "http://127.0.0.1:1/add")
    apply_with(workspace, monkeypatch, "submitted")
    app = App(workspace, llm=object(), echo=lambda *a: None)   # a later run
    by_hand = app.add_text("desc", "Service Desk", "Other Co")
    app.done_by_hand(by_hand.id)
    assert received == [] and app.sync_tracker() == 2
    workspace.set("tracker.url", url)
    assert app.sync_tracker() == 0 and app.sync_tracker() == 0
    assert [r["role"] for r in received] == ["DevOps & Cloud Engineer", "Service Desk"]


def test_old_applications_are_not_sent(workspace, tracker):
    """Applications from before the queue existed are copied into the tracker separately."""
    url, received = tracker
    workspace.set("tracker.url", url)
    app = App(workspace, llm=object(), echo=lambda *a: None)
    job = app.add_text("desc", "Old job", "Old Co")
    app.db.log_application(job.id, "auto", "submitted")
    assert app.sync_tracker() == 0 and received == []


def test_off_by_default(workspace, monkeypatch):
    status, messages = apply_with(workspace, monkeypatch, "submitted")
    assert status == "applied"
    assert not any("tracker" in m for m in messages)
