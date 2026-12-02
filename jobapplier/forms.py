"""Read and fill HTML application forms with Playwright (works inside iframes)."""
from __future__ import annotations

import re

from .rules import best_option, truthy

EXTRACT_JS = r"""
() => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const labelEl = el => {
    if (el.labels && el.labels.length) return el.labels[0];
    return el.closest('label');
  };
  const visible = el => {
    if (el.type === 'file') return true;
    const s = getComputedStyle(el);
    if (s.display === 'none' || s.visibility === 'hidden') return false;
    if (el.type === 'radio' || el.type === 'checkbox') {
      const l = labelEl(el);
      return el.offsetParent !== null || (l && l.offsetParent !== null);
    }
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const labelText = el => {
    let t = '';
    const l = labelEl(el);
    if (l) t = l.innerText;
    if (!t) t = el.getAttribute('aria-label') || '';
    if (!t && el.getAttribute('aria-labelledby'))
      t = el.getAttribute('aria-labelledby').split(/\s+/).map(i => (document.getElementById(i) || {}).innerText || '').join(' ');
    if (!t) t = el.getAttribute('placeholder') || '';
    if (!t) {
      let p = el.parentElement;
      for (let i = 0; i < 3 && p && !t; i++, p = p.parentElement) {
        const lab = p.querySelector('label, legend');
        if (lab && !lab.contains(el)) t = lab.innerText;
      }
    }
    return clean(t || el.name || '');
  };
  const groupLabel = (el, optionLabels) => {
    const fs = el.closest('fieldset');
    if (fs) { const lg = fs.querySelector('legend'); if (lg && clean(lg.innerText)) return clean(lg.innerText); }
    const rg = el.closest('[role="radiogroup"],[role="group"]');
    if (rg) {
      const by = rg.getAttribute('aria-labelledby');
      const t = rg.getAttribute('aria-label') || (by && (document.getElementById(by) || {}).innerText);
      if (clean(t)) return clean(t);
    }
    let p = el.parentElement;
    for (let i = 0; i < 6 && p; i++, p = p.parentElement) {
      let t = p.innerText || '';
      for (const o of optionLabels) t = t.split(o).join(' ');
      t = clean(t);
      if (t) return t.slice(0, 300);
    }
    return clean(el.name);
  };
  const isReq = el => el.required || el.getAttribute('aria-required') === 'true';
  const fields = []; const groups = {}; const firsts = {}; let n = 0;
  for (const el of document.querySelectorAll('input, select, textarea')) {
    const type = el.tagName === 'INPUT' ? (el.type || 'text').toLowerCase() : el.tagName.toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset', 'search', 'password'].includes(type)) continue;
    if (el.disabled || !visible(el)) continue;
    if (type === 'radio' || type === 'checkbox') {
      const key = type + ':' + (el.name || ('_' + n));
      let g = groups[key];
      if (!g) { g = groups[key] = {id: 'f' + (n++), kind: type, name: el.name || '', label: '', required: false, options: []}; fields.push(g); firsts[g.id] = el; }
      el.setAttribute('data-ja', g.id + '.' + g.options.length);
      g.options.push({label: labelText(el), value: el.value, checked: el.checked});
      g.required = g.required || isReq(el);
      continue;
    }
    const id = 'f' + (n++);
    el.setAttribute('data-ja', id);
    const f = {id, kind: type, name: el.name || '', label: labelText(el), required: isReq(el),
               value: type === 'file' ? '' : (el.value || ''), accept: el.accept || '',
               maxlength: el.maxLength > 0 ? el.maxLength : null};
    if (el.tagName === 'SELECT') {
      f.kind = el.multiple ? 'multiselect' : 'select';
      f.options = [...el.options].map(o => ({label: clean(o.text), value: o.value}));
    }
    fields.push(f);
  }
  for (const f of fields) {
    const el = firsts[f.id];
    if (!el) continue;
    if (f.kind === 'checkbox' && f.options.length === 1) f.label = f.options[0].label || groupLabel(el, []);
    else f.label = groupLabel(el, f.options.map(o => o.label).filter(Boolean));
  }
  return fields;
}
"""

BUTTONS_JS = r"""
() => {
  const out = []; let i = 0;
  for (const el of document.querySelectorAll('button, input[type=submit], input[type=button], a[role=button], [role=button], a')) {
    const r = el.getBoundingClientRect();
    if (!(r.width > 0 && r.height > 0) || el.disabled) continue;
    const text = (el.innerText || el.value || el.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim();
    if (!text || text.length > 60) continue;
    el.setAttribute('data-ja-btn', String(i));
    out.push({i: i++, text, tag: el.tagName.toLowerCase(), type: (el.type || '').toLowerCase(),
              role: el.getAttribute('role') || '', href: el.getAttribute('href') || ''});
  }
  return out;
}
"""

CAPTCHA_SEL = ("iframe[src*='recaptcha'], iframe[src*='hcaptcha'], iframe[src*='turnstile'], "
               "iframe[src*='captcha'], .g-recaptcha, .h-captcha, .cf-turnstile")

APPLY_RX = re.compile(r"^(easy apply|apply( now| for this (job|role|position)| on company (site|website))?|"
                      r"start (your )?application|i'?m interested)$", re.I)
NEXT_RX = re.compile(r"^(next|continue|save (and|&) continue|review( application)?|proceed|next step)\b", re.I)
SUBMIT_RX = re.compile(r"^(submit|send|apply|finish|complete)\b", re.I)
CONFIRM_RX = re.compile(r"thank(s| you)|application (has been |was )?(submitted|received|sent|complete)|"
                        r"we('ve| have) received|successfully (submitted|applied)|you('ve| have) applied", re.I)


def extract_fields(frame) -> list[dict]:
    try:
        return frame.evaluate(EXTRACT_JS)
    except Exception:
        return []


def best_frame(page):
    best, best_fields = page.main_frame, []
    for fr in page.frames:
        fields = extract_fields(fr)
        if len(fields) > len(best_fields):
            best, best_fields = fr, fields
    return best, best_fields


def buttons(frame) -> list[dict]:
    try:
        return frame.evaluate(BUTTONS_JS)
    except Exception:
        return []


def _is_control(b: dict) -> bool:
    return b["tag"] in ("button", "input") or b.get("role") == "button"


def find_next(btns: list[dict]) -> dict | None:
    return next((b for b in btns if _is_control(b) and NEXT_RX.match(b["text"])), None)


def find_submit(btns: list[dict]) -> dict | None:
    ctrl = [b for b in btns if _is_control(b)]
    return (next((b for b in ctrl if b["type"] == "submit" and SUBMIT_RX.match(b["text"])), None)
            or next((b for b in ctrl if SUBMIT_RX.match(b["text"])), None)
            or next((b for b in ctrl if b["type"] == "submit" and not NEXT_RX.match(b["text"])), None))


def click_button(frame, b: dict):
    frame.locator(f'[data-ja-btn="{b["i"]}"]').first.click(timeout=10000)


def has_captcha(page) -> bool:
    return any(fr.locator(CAPTCHA_SEL).count() for fr in page.frames)


def _check(loc, want: bool = True):
    try:
        loc.set_checked(want, timeout=2500)
    except Exception:
        loc.evaluate("(e, want) => { if (e.checked !== want) { (e.labels && e.labels[0] ? e.labels[0] : e).click(); } }", want)


def fill_field(frame, f: dict, plan: dict) -> str:
    """Apply one planned action. Returns a short log string."""
    act, val, fid, kind = plan["action"], plan.get("value"), f["id"], f["kind"]
    one = lambda sel: frame.locator(f'[data-ja="{sel}"]').first
    if act in ("skip", "ask") or val is None:
        return "skipped"
    if act == "upload":
        one(fid).set_input_files(str(val))
        return f"uploaded {str(val).split('/')[-1]}"
    if kind in ("select", "multiselect"):
        idx = plan.get("index") if plan.get("index") is not None else best_option(f.get("options", []), val)
        if idx is None:
            raise ValueError(f"no option matching '{val}'")
        one(fid).select_option(index=idx)
        return f"selected '{f['options'][idx]['label']}'"
    if kind == "radio":
        idx = plan.get("index") if plan.get("index") is not None else best_option(f.get("options", []), val)
        if idx is None:
            raise ValueError(f"no option matching '{val}'")
        _check(one(f"{fid}.{idx}"))
        return f"chose '{f['options'][idx]['label']}'"
    if kind == "checkbox":
        opts = f.get("options", [])
        if len(opts) == 1:
            _check(one(f"{fid}.0"), truthy(val))
            return "checked" if truthy(val) else "unchecked"
        wanted = val if isinstance(val, list) else [v.strip() for v in str(val).split(",")]
        picked = []
        for w in wanted:
            idx = best_option(opts, w)
            if idx is not None:
                _check(one(f"{fid}.{idx}"))
                picked.append(opts[idx]["label"])
        return f"checked {picked}"
    text = str(val)
    if f.get("maxlength"):
        text = text[: f["maxlength"]]
    one(fid).fill(text)
    return f"filled ({len(text)} chars)"
