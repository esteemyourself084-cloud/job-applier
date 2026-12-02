"""Open the application page in your browser, fill it in, and (only when every
safety check passes) submit. Otherwise it leaves the filled form for you to check
and submit yourself."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import forms
from .models import Job
from .profile import Profile
from .rules import is_guarded, plan_rule
from .util import host

PLAN_SYSTEM = """You fill in job application form fields for a candidate. Use ONLY facts from the
candidate's CV and saved answers. For each field return an action:
- "fill"/"choose" with a value when the CV clearly supports the answer
- "skip" for optional marketing opt-ins, newsletters and anything irrelevant
- "ask" when the answer is a personal choice or a fact not in the CV/answers
  (legal eligibility, salary, notice, availability, demographics, health, criminal record,
  yes/no claims about skills the CV doesn't clearly show)
For open questions (e.g. "Why do you want to work here?", "Describe your experience with X")
write a concise, specific answer (max 150 words, or within any stated limit) grounded in the CV
and the job, in first person, British English, and set "generated": true.
For select/radio fields, the value must be one of the option labels exactly."""

PLAN_USER = """CANDIDATE CV: {cv}

SAVED ANSWERS: {answers}

JOB: {job}

FIELDS (JSON): {fields}

Return JSON: {{"<field id>": {{"action": "fill|choose|skip|ask", "value": "...", "generated": true|false}}}}"""


@dataclass
class Result:
    status: str                       # submitted | submitted_by_user | prefilled | needs_manual | unconfirmed | failed
    notes: list[str] = field(default_factory=list)
    screenshot: str = ""
    log: list[dict] = field(default_factory=list)


class Applier:
    def __init__(self, cfg, llm, profile: Profile, ask: Callable[[dict], str | None] | None = None,
                 interactive: bool = True, echo=print):
        self.cfg, self.llm, self.profile = cfg, llm, profile
        self.ask, self.interactive, self.echo = ask, interactive, echo

    # ---------- planning ----------
    def plan(self, fields: list[dict], job: Job, files: dict, letter: str) -> dict:
        plans, todo = {}, []
        for f in fields:
            p = plan_rule(f, self.profile, files, letter, self.cfg.get("apply.eeo_policy", "decline"))
            if p is None:
                todo.append(f)
            else:
                plans[f["id"]] = p
        if todo and self.llm is not None:
            slim = [{k: f.get(k) for k in ("id", "kind", "label", "required", "maxlength")} |
                    ({"options": [o.get("label") for o in f["options"]]} if f.get("options") else {})
                    for f in todo]
            answers = {k: v for k, v in self.profile.answers.items() if k != "extra_facts"}
            try:
                r = self.llm.json(PLAN_SYSTEM, PLAN_USER.format(
                    cv=self.profile.compact(), answers=json.dumps(answers), job=job.as_prompt(3000),
                    fields=json.dumps(slim)), max_tokens=3000)
            except Exception as e:
                self.echo(f"  ! could not plan fields with the model: {e}")
                r = {}
            for f in todo:
                p = r.get(f["id"]) if isinstance(r, dict) else None
                if not isinstance(p, dict) or p.get("action") not in ("fill", "choose", "skip", "ask"):
                    p = {"action": "ask" if f.get("required") else "skip"}
                if is_guarded(f.get("label", "")) and p["action"] != "skip":
                    p = {"action": "ask", "reason": "guarded question"}
                p["source"] = "model"
                p["review"] = bool(p.get("generated"))
                plans[f["id"]] = p
        for f in fields:
            plans.setdefault(f["id"], {"action": "ask" if f.get("required") else "skip"})
        return plans

    def resolve_asks(self, fields, plans) -> list[str]:
        unresolved = []
        for f in fields:
            p = plans[f["id"]]
            if p["action"] != "ask":
                continue
            ans = self.ask(f) if (self.ask and self.interactive) else None
            if ans:
                p.update(action="choose" if f.get("options") else "fill", value=ans, source="you")
            else:
                unresolved.append(f.get("label") or f["id"])
        return unresolved

    # ---------- main flow ----------
    def apply(self, job: Job, files: dict, letter: str, out_dir: Path, submit: bool = False) -> Result:
        res = Result(status="failed")
        target = job.target_url
        if not target:
            res.notes.append("job has no URL")
            return res
        from .browser import launch
        with launch(self.cfg) as ctx:
            page = ctx.new_page()
            page.goto(target, wait_until="domcontentloaded", timeout=60000)
            self._settle(page)
            unresolved, generated, submit_btn, frame = [], [], None, None
            for step in range(12):
                if forms.has_captcha(page):
                    res.notes.append("CAPTCHA on page - left for you")
                    unresolved.append("captcha")
                    break
                frame, fields = forms.best_frame(page)
                if len(fields) < 2 and step < 3:
                    btns = forms.buttons(page.main_frame)
                    apply_btn = next((b for b in btns if forms.APPLY_RX.match(b["text"])), None)
                    if apply_btn:
                        n_pages = len(ctx.pages)
                        forms.click_button(page.main_frame, apply_btn)
                        self._settle(page)
                        if len(ctx.pages) > n_pages:  # opened company site in a new tab
                            page = ctx.pages[-1]
                            self._settle(page)
                        continue
                if not fields:
                    res.notes.append("no application form found (login needed or external site)")
                    unresolved.append("form")
                    break
                if any(f["kind"] == "password" for f in fields) or page.locator("input[type=password]").count():
                    res.notes.append("site asks you to log in")
                    if self.interactive and not self.cfg.get("browser.headless"):
                        input("  Log in in the browser window, then press Enter here... ")
                        self._settle(page)
                        continue
                    unresolved.append("login")
                    break
                plans = self.plan(fields, job, files, letter)
                unresolved += self.resolve_asks(fields, plans)
                for f in fields:
                    p = plans[f["id"]]
                    try:
                        msg = forms.fill_field(frame, f, p)
                    except Exception as e:
                        msg = f"ERROR {e}"
                        if f.get("required"):
                            unresolved.append(f.get("label") or f["id"])
                    if p.get("review") and p["action"] in ("fill", "choose"):
                        generated.append({"question": f.get("label"), "answer": p.get("value")})
                    res.log.append({"field": f.get("label"), "kind": f["kind"], "action": p["action"],
                                    "source": p.get("source", ""), "result": msg})
                btns = forms.buttons(frame)
                nxt, sub = forms.find_next(btns), forms.find_submit(btns)
                if nxt and not sub:
                    forms.click_button(frame, nxt)
                    self._settle(page)
                    continue
                submit_btn = sub
                break

            shot = out_dir / "form_filled.png"
            self._shot(page, shot)
            res.screenshot = str(shot)
            if generated:
                (out_dir / "generated_answers.json").write_text(json.dumps(generated, indent=2), "utf-8")

            form_host = host(frame.url if frame is not None else page.url) or host(page.url)
            allowed = any(h == "*" or form_host == h or form_host.endswith("." + h)
                          for h in self.cfg.get("apply.auto_submit_hosts", []))
            reasons = []
            if not submit:
                reasons.append("submit not requested")
            if not allowed:
                reasons.append(f"{form_host} is not in apply.auto_submit_hosts")
            if unresolved:
                reasons.append(f"unanswered: {unresolved}")
            if generated and not self.cfg.get("apply.allow_generated_answers_in_auto"):
                reasons.append(f"{len(generated)} AI-written answer(s) need your review")
            if not submit_btn:
                reasons.append("no submit button found")

            if not reasons:
                forms.click_button(frame, submit_btn)
                self._settle(page, 6000)
                text = page.inner_text("body") if page.locator("body").count() else ""
                self._shot(page, out_dir / "after_submit.png")
                if forms.CONFIRM_RX.search(text):
                    res.status = "submitted"
                else:
                    res.status = "unconfirmed"
                    res.notes.append("clicked submit but saw no confirmation - check after_submit.png")
                return res

            res.notes += reasons
            if self.interactive and not self.cfg.get("browser.headless"):
                self.echo("\n  The form is filled in the browser window. Reasons it was not auto-submitted:")
                for r in reasons:
                    self.echo(f"   - {r}")
                for g in generated:
                    self.echo(f"   [AI answer] {g['question'][:70]}: {str(g['answer'])[:120]}...")
                input("  Check everything, edit if needed, submit it yourself, then press Enter here... ")
                yn = input("  Did you submit the application? [y/N] ").strip().lower()
                res.status = "submitted_by_user" if yn.startswith("y") else "prefilled"
            else:
                res.status = "needs_manual" if unresolved else "prefilled"
        return res

    @staticmethod
    def _settle(page, ms: int = 2500):
        try:
            page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass
        page.wait_for_timeout(ms)

    @staticmethod
    def _shot(page, path: Path):
        try:
            page.screenshot(path=str(path), full_page=True)
        except Exception:
            pass


def polite_delay(cfg):
    lo, hi = cfg.get("apply.delay_seconds", [30, 90])
    import random
    time.sleep(random.uniform(float(lo), float(hi)))
