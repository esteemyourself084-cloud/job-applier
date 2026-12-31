"""Deterministic form-field mapping. Anything personal, legal or demographic is
answered ONLY from answers.json (or by asking you) - never guessed by the model."""
from __future__ import annotations

import difflib
import re

from .profile import Profile

TEXT_KINDS = {"text", "email", "tel", "url", "number", "textarea", "date", ""}

# Diversity / monitoring questions -> answers.json key "eeo_<name>"
EEO_KEYS = [
    ("sexual_orientation", r"sexual orientation"),
    ("gender", r"gender|\bsex\b|transgender|\btrans\b|pronoun"),
    ("ethnicity", r"\brace\b|racial|ethnic"),
    ("disability", r"disab|neurodiver"),
    ("veteran", r"veteran|armed forces|military|served in the"),
    ("religion", r"religio|belief"),
    ("marital_status", r"marital"),
    ("caring", r"caring responsibilit"),
    ("socioeconomic", r"socio-?economic"),
]
EEO = re.compile("|".join(rx for _, rx in EEO_KEYS), re.I)
OTHER_SENSITIVE = re.compile(r"criminal|convict|offen[cs]e|nationality|caste|"
                             r"immigration|health condition|medical", re.I)
DECLINE = re.compile(r"prefer not|decline|do not wish|don't wish|rather not|not to (say|disclose|answer)|"
                     r"choose not|not specified|i don.t want", re.I)

# (answers.json key, label regex). Order matters.
ANSWER_KEYS = [
    ("date_of_birth", r"date of birth|\bdob\b|birth ?date"),
    ("requires_sponsorship", r"sponsor|\bvisa\b"),
    ("right_to_work", r"(right|eligib|authori[sz]|permit|legally|entitled|allowed).{0,40}\bwork|work.{0,25}(permit|authori[sz])"),
    ("criminal_convictions", r"criminal|convict|unspent|offen[cs]e"),
    ("notice_period", r"notice"),
    ("current_salary", r"current (salary|base|compensation|pay)"),
    ("salary_expectation", r"salary|compensation|pay expectation|desired pay|expected pay|remuneration"),
    ("day_rate", r"day rate|daily rate|hourly rate"),
    ("willing_to_relocate", r"relocat"),
    ("over_18", r"\b18\b"),
    ("security_clearance", r"clearance|\bsc\b|\bdv\b|bpss|nppv"),
    ("driving_licence", r"driv(ing|er'?s?) licen[cs]e|full uk licen|own (car|transport)"),
    ("start_date", r"start date|available to start|earliest (start|date)|when can you start|availability"),
    ("years_experience", r"years of (relevant |professional |commercial )?experience|how many years"),
    ("how_heard", r"how did you (hear|find|learn)|where did you (hear|see|find)|referr(al|ed) (source|by)"),
    ("privacy_consent", r"privacy|consent|data (protection|processing)|gdpr|terms (and|&) conditions|i agree|"
                        r"i confirm|i acknowledge|i certify|retain (my|your) (data|details|cv)|information.*(true|accurate)"),
]

CONTACT = [
    (r"first.?name|given name|forename", lambda p: p.first),
    (r"last.?name|surname|family name", lambda p: p.last),
    (r"preferred (first )?name", lambda p: p.basics.get("preferred_name") or p.first),
    (r"^\W*(full |legal |your )?name\W*$|full name|legal name", lambda p: p.name),
    (r"e-?mail", lambda p: p.basics.get("email", "")),
    (r"phone|mobile|telephone|contact number", lambda p: p.basics.get("phone", "")),
    (r"linkedin", lambda p: p.link(r"linkedin")),
    (r"github", lambda p: p.link(r"github")),
    (r"portfolio|website|personal (site|url|page)|blog", lambda p: p.link(r"portfolio|website|site|blog")),
    (r"post ?code|zip", lambda p: p.basics.get("postcode", "")),
    (r"^\W*(city|town)\b", lambda p: p.basics.get("city", "")),
    (r"^\W*country\b", lambda p: p.basics.get("country", "")),
    (r"(street|home|postal) address|address line", lambda p: p.basics.get("address", "")),
    (r"(current|most recent|present) (company|employer)", lambda p: p.current_role().get("company", "")),
    (r"(current|most recent|present) (job )?(title|role|position)", lambda p: p.current_role().get("title", "")),
    (r"^\W*location\W*$|where are you (based|located)|where do you live|current location", lambda p: p.basics.get("location", "")),
]


def norm(s) -> str:
    return re.sub(r"\s+", " ", str(s if s is not None else "")).strip().lower()


def truthy(v) -> bool:
    return norm(v) in {"yes", "true", "y", "1", "agree", "i agree", "checked", "on"} or v is True


def best_option(options: list[dict], value) -> int | None:
    v = norm(value)
    if not v:
        return None
    labels = [norm(o.get("label")) or norm(o.get("value")) for o in options]
    for i, l in enumerate(labels):
        if l == v or norm(options[i].get("value")) == v:
            return i
    if v in {"yes", "true", "y"} or v in {"no", "false", "n"}:
        want = "yes" if v in {"yes", "true", "y"} else "no"
        for i, l in enumerate(labels):
            if re.match(rf"^{want}\b", l):
                return i
        if want == "no":  # e.g. "I am not a protected veteran", "I don't have a disability"
            for i, l in enumerate(labels):
                if re.search(r"\bnot\b|\bno\b|n't|\bnever\b|\bnone\b", l) and not DECLINE.search(l):
                    return i
    for i, l in enumerate(labels):
        if len(l) >= 3 and norm(options[i].get("value")) and (v in l or l in v):
            return i
    m = difflib.get_close_matches(v, labels, n=1, cutoff=0.6)
    return labels.index(m[0]) if m else None


def _has_value(f: dict) -> bool:
    k = f["kind"]
    if k in ("radio", "checkbox"):
        return any(o.get("checked") for o in f.get("options", []))
    if k == "file":
        return False
    if k in ("select", "multiselect"):
        return bool(f.get("value"))
    return bool(norm(f.get("value")))


def plan_rule(f: dict, profile: Profile, files: dict, letter: str, eeo_policy: str = "decline") -> dict | None:
    """Return an action dict, or None if the model should decide."""
    label = f.get("label", "")
    kind = f["kind"]
    a = profile.answers

    if kind == "file":
        if re.search(r"cover|letter|motivation", label, re.I):
            return {"action": "upload", "value": files.get("letter_pdf"), "source": "files"} if files.get("letter_pdf") else {"action": "skip"}
        cv = files.get("cv_docx") if re.search(r"docx?\b", f.get("accept", "")) and "pdf" not in f.get("accept", "") else files.get("cv_pdf")
        return {"action": "upload", "value": cv, "source": "files"}

    if kind == "textarea" and re.search(r"cover letter|covering letter", label, re.I):
        return {"action": "fill", "value": letter, "source": "letter", "review": True}

    if _has_value(f):
        return {"action": "skip", "reason": "already filled"}

    if EEO.search(label):
        key = next(k for k, rx in EEO_KEYS if re.search(rx, label, re.I))
        saved = a.get(f"eeo_{key}")
        if saved not in (None, ""):
            if f.get("options"):
                if best_option(f["options"], saved) is not None:
                    return {"action": "choose", "value": saved, "source": "answers"}
            else:
                return {"action": "fill", "value": saved, "source": "answers"}
        if eeo_policy == "decline" and f.get("options"):
            for i, o in enumerate(f["options"]):
                if DECLINE.search(o.get("label", "")):
                    return {"action": "choose", "value": o.get("label"), "index": i, "source": "eeo_policy"}
        return {"action": "ask"} if f.get("required") else {"action": "skip", "reason": "optional demographic question"}

    for key, rx in ANSWER_KEYS:
        if re.search(rx, label, re.I):
            if key in a and a[key] not in (None, ""):
                val = a[key]
                if kind == "checkbox" and len(f.get("options", [])) == 1:
                    return {"action": "check", "value": truthy(val), "source": "answers"}
                return {"action": "choose" if f.get("options") else "fill", "value": val, "source": "answers"}
            return {"action": "ask", "reason": f"answers.json has no '{key}'"}

    if OTHER_SENSITIVE.search(label):
        return {"action": "ask"} if f.get("required") else {"action": "skip", "reason": "sensitive, optional"}

    if kind == "select" and f.get("required"):
        real = [i for i, o in enumerate(f.get("options", [])) if norm(o.get("value")) and
                not re.match(r"^\W*(select|choose|please|--|pick)", norm(o.get("label")))]
        if len(real) == 1:
            return {"action": "choose", "value": f["options"][real[0]].get("label"), "index": real[0],
                    "source": "only option"}

    if kind in TEXT_KINDS or kind == "select":
        for rx, getter in CONTACT:
            if re.search(rx, label, re.I):
                val = getter(profile)
                if val:
                    return {"action": "choose" if kind == "select" else "fill", "value": val, "source": "profile"}
                break
    return None


def is_guarded(label: str) -> bool:
    """Labels the model must never answer on its own."""
    return bool(EEO.search(label) or OTHER_SENSITIVE.search(label)
                or any(re.search(rx, label, re.I) for _, rx in ANSWER_KEYS))
