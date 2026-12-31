"""Response-rate tracking: which applications got replies, and what they had in common."""
from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict

# Ordered from worst to best; "replied" means any human response that wasn't an outright no.
OUTCOMES = ["rejected", "replied", "interview", "offer"]
POSITIVE = {"replied", "interview", "offer"}
ALIASES = {"reply": "replied", "response": "replied", "interviewed": "interview", "int": "interview",
           "no": "rejected", "reject": "rejected", "declined": "rejected", "job": "offer", "hired": "offer"}


def normalise(outcome: str) -> str:
    o = ALIASES.get(outcome.strip().lower(), outcome.strip().lower())
    if o not in OUTCOMES:
        raise ValueError(f"outcome must be one of: {', '.join(OUTCOMES)}")
    return o


def _days_since(iso: str) -> int:
    try:
        t = dt.datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return 0
    return (dt.datetime.now(dt.timezone.utc) - t).days


def _band(score) -> str:
    if score is None:
        return "unscored"
    s = float(score)
    return "80+" if s >= 80 else "70-79" if s >= 70 else "60-69" if s >= 60 else "<60"


def summarise(rows, no_reply_after_days: int = 14) -> dict:
    """rows: DB.applied_rows(). Returns totals and rates, broken down several ways."""
    groups = {"source": defaultdict(list), "score": defaultdict(list), "variant": defaultdict(list),
              "week": defaultdict(list)}
    totals = defaultdict(int)
    waiting, ghosted = [], []
    for r in rows:
        outcome = r["outcome"] or ""
        age = _days_since(r["applied_at"])
        if not outcome:
            (ghosted if age >= no_reply_after_days else waiting).append(r)
        totals["applied"] += 1
        if outcome in POSITIVE:
            totals["responses"] += 1
        if outcome in ("interview", "offer"):
            totals["interviews"] += 1
        if outcome == "offer":
            totals["offers"] += 1
        if outcome == "rejected":
            totals["rejected"] += 1
        groups["source"][r["source"] or "?"].append(outcome)
        groups["score"][_band(r["score"])].append(outcome)
        groups["variant"][r["variant"] or "default"].append(outcome)
        week = (r["applied_at"] or "")[:10]
        try:
            d = dt.date.fromisoformat(week)
            week = (d - dt.timedelta(days=d.weekday())).isoformat()
        except ValueError:
            pass
        groups["week"][week].append(outcome)

    def rate(outs):
        n = len(outs)
        pos = sum(o in POSITIVE for o in outs)
        iv = sum(o in ("interview", "offer") for o in outs)
        return {"applied": n, "responses": pos, "interviews": iv,
                "response_rate": round(100 * pos / n, 1) if n else 0.0,
                "interview_rate": round(100 * iv / n, 1) if n else 0.0}

    n = totals["applied"]
    return {
        "totals": dict(totals, waiting=len(waiting), no_reply=len(ghosted),
                       response_rate=round(100 * totals["responses"] / n, 1) if n else 0.0,
                       interview_rate=round(100 * totals["interviews"] / n, 1) if n else 0.0),
        "by": {k: {g: rate(v) for g, v in sorted(d.items())} for k, d in groups.items()},
        "no_reply": [{"id": r["id"], "title": r["title"], "company": r["company"],
                      "days": _days_since(r["applied_at"])} for r in ghosted],
    }


def render(summary: dict, min_for_compare: int = 10) -> str:
    t = summary["totals"]
    out = []
    if not t.get("applied"):
        return "No applications submitted yet."
    out.append(f"Applications sent:  {t['applied']}")
    out.append(f"Responses:          {t.get('responses', 0)}  ({t['response_rate']}%)")
    out.append(f"Interviews:         {t.get('interviews', 0)}  ({t['interview_rate']}%)")
    out.append(f"Offers:             {t.get('offers', 0)}")
    out.append(f"Rejections:         {t.get('rejected', 0)}")
    out.append(f"Still waiting:      {t['waiting']}   No reply after 14+ days: {t['no_reply']}")
    labels = {"week": "By week applied", "source": "By job source", "score": "By fit score",
              "variant": "By CV version"}
    for key in ("week", "source", "score", "variant"):
        rows = summary["by"].get(key) or {}
        if key == "variant" and len(rows) < 2:
            continue
        out.append("")
        out.append(labels[key])
        for name, r in rows.items():
            out.append(f"  {name:<16} {r['applied']:>4} sent  {r['responses']:>3} replies ({r['response_rate']:>5}%)"
                       f"  {r['interviews']:>3} interviews")
    small = [k for k, v in (summary["by"].get("variant") or {}).items() if v["applied"] < min_for_compare]
    if len(summary["by"].get("variant") or {}) >= 2 and small:
        out.append(f"  (fewer than {min_for_compare} applications for {', '.join(small)}: too few to compare yet)")
    return "\n".join(out)
