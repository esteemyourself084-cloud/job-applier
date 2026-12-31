"""One company board that has gone must not lose the other companies' jobs."""
import pytest

from jobapplier import sources

LISTS = {"greenhouse": "boards", "lever": "companies", "ashby": "boards", "workable": "boards",
         "smartrecruiters": "boards", "recruitee": "boards", "jobvite": "boards"}


class Response:
    def __init__(self, name):
        job = {"id": "1", "title": "DevOps Engineer", "text": "DevOps Engineer", "name": "DevOps Engineer"}
        self.data = [job] if name == "lever" else {k: [job] for k in ("jobs", "offers", "content")}
        self.text = '<table><tr><td><a href="/good/job/o1">DevOps Engineer</a></td></tr></table>'

    def json(self):
        return self.data


@pytest.mark.parametrize("name", LISTS)
def test_dead_board_is_skipped(workspace, name):
    class HTTP:
        def get(self, url, **kw):
            if "gone" in url:
                raise RuntimeError("404 Not Found")
            return Response(name)

    workspace.set(f"sources.{name}.{LISTS[name]}", ["gone", "good"])
    module = next(s for s in sources.SOURCES if s.NAME == name)
    messages = []
    jobs = module.fetch(workspace, HTTP(), messages.append)
    assert [j.title for j in jobs] == ["DevOps Engineer"]
    assert len(messages) == 1 and "gone" in messages[0]
