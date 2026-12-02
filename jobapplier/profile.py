"""The candidate: master CV (single source of truth) + standard application answers."""
from __future__ import annotations

import json
import re
from pathlib import Path


def _collect(obj, out: list):
    if isinstance(obj, dict):
        for v in obj.values():
            _collect(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _collect(v, out)
    elif obj is not None and not isinstance(obj, bool):
        out.append(str(obj))


TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9+#./_-]*[A-Za-z0-9+#]|[A-Za-z0-9]")


def word_set(text: str) -> set[str]:
    toks = set()
    for t in TOKEN.findall(text):
        low = t.lower()
        toks.add(low)
        for part in re.split(r"[/._-]", low):
            if part:
                toks.add(part)
    return toks


class Profile:
    def __init__(self, cv: dict, answers: dict | None = None):
        cv = {k: v for k, v in cv.items() if not k.startswith("_")}
        self.cv = cv
        self.answers = {k: v for k, v in (answers or {}).items() if not k.startswith("_")}
        for key, prefix in (("experience", "exp"), ("projects", "proj")):
            for i, item in enumerate(cv.get(key, []) or []):
                item.setdefault("id", f"{prefix}{i + 1}")
                item.setdefault("bullets", [])
        b = cv.setdefault("basics", {})
        self.basics = b
        parts = (b.get("name") or "").split()
        self.first = b.get("first_name") or (parts[0] if parts else "")
        self.last = b.get("last_name") or (" ".join(parts[1:]) if len(parts) > 1 else "")
        texts: list[str] = []
        _collect(cv, texts)
        _collect(self.answers.get("extra_facts", []), texts)
        self.corpus = "\n".join(texts).lower()
        self.words = word_set(self.corpus)

    @classmethod
    def load(cls, cv_path: Path, answers_path: Path | None = None) -> "Profile":
        cv = json.loads(Path(cv_path).read_text("utf-8"))
        answers = {}
        if answers_path and Path(answers_path).exists():
            answers = json.loads(Path(answers_path).read_text("utf-8"))
        return cls(cv, answers)

    @property
    def name(self) -> str:
        return self.basics.get("name", "")

    def link(self, pattern: str) -> str:
        for l in self.basics.get("links", []) or []:
            if re.search(pattern, f"{l.get('label', '')} {l.get('url', '')}", re.I):
                return l.get("url", "")
        return ""

    def compact(self) -> str:
        return json.dumps(self.cv, ensure_ascii=False, separators=(",", ":"))

    def current_role(self) -> dict:
        exp = self.cv.get("experience") or []
        return exp[0] if exp else {}
