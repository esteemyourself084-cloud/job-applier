"""Open the application page in your browser, fill it in, and (only when every
safety check passes) submit. Otherwise it leaves the filled form for you to check
and submit yourself."""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import forms
from .models import Job
from .profile import Profile
from .rules import is_guarded, plan_rule, truthy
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
    status: str                       # submitted | submitted_by_user | prefilled | needs_manual | by_hand | closed | unconfirmed | failed
    notes: list[str] = field(default_factory=list)
    screenshot: str = ""
    log: list[dict] = field(default_factory=list)
    host: str = ""                    # the site it ended on (Adzuna links lead to many different sites)
    login: bool = False               # that site wants you to sign in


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
            uploaded = {"cv": False, "letter": False}
            clicked_apply: set = set()
            seen_form = quick = False

            def consent_gate(fr, flds) -> bool:
                return len(flds) <= 3 and forms.find_consent(forms.buttons(fr)) is not None
            consent_ok = truthy(self.profile.answers.get("privacy_consent"))
            for step in range(12):
                res.host = host(page.url)
                if forms.host_in(res.host, self.cfg.get("apply.hand_only_hosts")):
                    res.status = "by_hand"
                    res.notes.append(f"{res.host} doesn't allow automated applications - apply there yourself")
                    return res
                if not seen_form and forms.is_closed(page):
                    self._shot(page, out_dir / "form_filled.png")
                    res.screenshot = str(out_dir / "form_filled.png")
                    res.status = "closed"
                    res.notes.append("the job has closed")
                    return res
                if forms.has_captcha(page):
                    res.notes.append("CAPTCHA on page - left for you")
                    unresolved.append("captcha")
                    break
                if forms.signed_out(page):
                    res.login = True
                    res.notes.append("site asks you to log in (your session has expired)")
                    unresolved.append("login")
                    break
                why = forms.blocked_reason(page)
                if why and forms.HUMAN_RX.search(why):
                    res.notes.append(f"{host(page.url)} asks you to prove you're human - left for you (CAPTCHA)")
                    unresolved.append("captcha")
                    break
                if why:
                    res.notes.append(f"{host(page.url)} blocked the automated browser (\"{why[:90]}\"). "
                                     f"Sign in to it once with `jobapplier login https://{host(page.url)}`")
                    unresolved.append("blocked by site")
                    break
                frame, fields = forms.best_frame(page)
                quick = forms.quick_apply(page, self.profile.basics.get("email", ""))
                if quick:
                    seen_form = True
                is_form = seen_form or forms.looks_like_application(fields) or consent_gate(frame, fields)
                if not is_form and step < 5:
                    # still on the advert (job boards have search/alert forms): click Apply
                    btns = forms.buttons(page.main_frame)
                    apply_btn = forms.find_apply(btns)
                    key = (page.url, apply_btn["text"]) if apply_btn else None
                    if apply_btn and key not in clicked_apply:
                        clicked_apply.add(key)
                        n_pages = len(ctx.pages)
                        forms.click_button(page.main_frame, apply_btn)
                        self._settle(page)
                        if len(ctx.pages) > n_pages:  # opened company site in a new tab
                            page = ctx.pages[-1]
                            self._settle(page)
                        continue
                if page.locator("input[type=password]").count():
                    pass  # login wall, handled below
                elif not fields and not quick:
                    res.notes.append("no application form found (login needed or external site)")
                    unresolved.append("form")
                    break
                if any(f["kind"] == "password" for f in fields) or page.locator("input[type=password]").count():
                    res.notes.append("site asks you to log in")
                    if self.interactive and not self.cfg.get("browser.headless"):
                        input("  Log in in the browser window, then press Enter here... ")
                        self._settle(page)
                        continue
                    res.login = True
                    unresolved.append("login")
                    break
                if forms.looks_like_application(fields):
                    seen_form = True
                plans = self.plan(fields, job, files, letter)
                step_unresolved = self.resolve_asks(fields, plans)
                for f in fields:
                    p = plans[f["id"]]
                    try:
                        msg = forms.fill_field(frame, f, p)
                    except Exception as e:
                        msg = f"ERROR {str(e).splitlines()[0][:200]}"
                        if f.get("required"):
                            step_unresolved.append(f.get("label") or f["id"])
                    if p["action"] == "upload" and not msg.startswith("ERROR"):
                        uploaded["letter" if p.get("value") == files.get("letter_pdf") else "cv"] = True
                    if p.get("review") and p["action"] in ("fill", "choose"):
                        generated.append({"question": f.get("label"), "answer": p.get("value")})
                    res.log.append({"field": f.get("label"), "kind": f["kind"], "action": p["action"],
                                    "source": p.get("source", ""), "result": msg})
                btns = forms.buttons(frame)
                # A data-consent gate before the real form: accept it if answers.json says so.
                consent = forms.find_consent(btns)
                if consent and len(fields) <= 3 and not any(f["kind"] == "file" for f in fields):
                    if consent_ok and not step_unresolved:
                        res.log.append({"field": "data consent", "kind": "button", "action": "click",
                                        "source": "answers.privacy_consent", "result": consent["text"]})
                        forms.click_button(frame, consent)
                        self._settle(page)
                        continue
                    unresolved += step_unresolved or ["data consent (set privacy_consent in answers.json)"]
                    break
                unresolved += step_unresolved
                # Sites that hide the file input behind a "Select"/"Upload" button or menu.
                for b in forms.upload_triggers(btns):
                    which = "letter" if re.search(r"cover|letter|motivation", b["text"] + " " + b.get("ctx", ""), re.I) \
                        and not re.search(r"resume|\bcv\b", b["text"], re.I) else "cv"
                    path = files.get("letter_pdf") if which == "letter" else files.get("cv_pdf")
                    if uploaded[which] or not path:
                        continue
                    ok = forms.upload_via_chooser(frame, b, path)
                    uploaded[which] = ok
                    res.log.append({"field": f"{which} upload ({b['text']})", "kind": "file", "action": "upload",
                                    "source": "files", "result": "uploaded" if ok else "ERROR no file picker opened"})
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
            if not seen_form:
                reasons.append("this page doesn't look like an application form (no CV upload or name fields)")
            if not uploaded["cv"] and any(e["field"].startswith("cv upload") for e in res.log):
                reasons.append("couldn't attach your CV")
            if quick and not forms.mentions_job(self._body(page), job.title, job.company):
                reasons.append("the one-click apply window is for a different job (this advert has probably closed)")

            if not reasons:
                before = self._body(page)
                forms.click_button(frame, submit_btn)
                self._settle(page, 6000)
                text = self._body(page)
                self._shot(page, out_dir / "after_submit.png")
                new_confirm = len(forms.CONFIRM_RX.findall(text)) > len(forms.CONFIRM_RX.findall(before))
                if new_confirm:
                    res.status = "submitted"
                elif page.locator("input[type=password]").count():
                    res.status, res.login, res.host = "needs_manual", True, host(page.url)
                    res.notes.append(f"{host(page.url)} asks you to sign in - run `jobapplier login` and sign in there once")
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
    def _body(page) -> str:
        try:
            return "\n".join(fr.inner_text("body") for fr in page.frames if fr.locator("body").count())
        except Exception:
            try:
                return page.inner_text("body")
            except Exception:
                return ""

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
