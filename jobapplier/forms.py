"""Read and fill HTML application forms with Playwright (works inside iframes)."""
from __future__ import annotations

import re

from .rules import best_option, truthy

EXTRACT_JS = r"""
() => {
  // Some sites (SmartRecruiters) build their forms from web components, whose real inputs
  // sit in shadow roots that querySelectorAll doesn't look inside.
  const deepAll = (sel, root = document, out = []) => {
    for (const e of root.querySelectorAll('*')) {
      if (e.matches(sel)) out.push(e);
      if (e.shadowRoot) deepAll(sel, e.shadowRoot, out);
    }
    return out;
  };
  const shadowHost = el => { const r = el.getRootNode(); return r instanceof ShadowRoot ? r.host : null; };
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
    const h = shadowHost(el);
    if (!t && h) t = h.getAttribute('label') || h.getAttribute('aria-label') || '';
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
  const isReq = el => el.required || el.getAttribute('aria-required') === 'true' ||
    !!(shadowHost(el) && shadowHost(el).hasAttribute('required'));
  const fields = []; const groups = {}; const firsts = {}; let n = 0;
  for (const el of deepAll('input, select, textarea')) {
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
  // Some sites (SmartRecruiters) build their forms from web components, whose real inputs
  // sit in shadow roots that querySelectorAll doesn't look inside.
  const deepAll = (sel, root = document, out = []) => {
    for (const e of root.querySelectorAll('*')) {
      if (e.matches(sel)) out.push(e);
      if (e.shadowRoot) deepAll(sel, e.shadowRoot, out);
    }
    return out;
  };
  const shadowHost = el => { const r = el.getRootNode(); return r instanceof ShadowRoot ? r.host : null; };
  const out = []; let i = 0;
  deepAll('[data-ja-btn]').forEach(e => e.removeAttribute('data-ja-btn'));
  for (const el of deepAll('button, input[type=submit], input[type=button], a[role=button], [role=button], a')) {
    const r = el.getBoundingClientRect();
    if (!(r.width > 0 && r.height > 0) || el.disabled) continue;
    const text = (el.innerText || el.value || el.getAttribute('aria-label') ||
                  (shadowHost(el) || {}).innerText || '').replace(/\s+/g, ' ').trim();
    if (!text || text.length > 60) continue;
    el.setAttribute('data-ja-btn', String(i));
    let ctx = '';
    for (let p = el.parentElement, k = 0; p && k < 5 && !ctx; p = p.parentElement, k++) {
      const t = (p.innerText || '').replace(/\s+/g, ' ').trim();
      if (t.length > text.length + 3) ctx = t.slice(0, 160);
    }
    const cookie = !!el.closest('[id*=cookie i],[class*=cookie i],[id*=onetrust i],[class*=onetrust i],' +
                                '[id*=cmp i],[class*=cmp-],[aria-label*=cookie i],[id*=didomi i],[class*=didomi i]');
    out.push({i: i++, text, tag: el.tagName.toLowerCase(), type: (el.type || '').toLowerCase(),
              role: el.getAttribute('role') || '', href: el.getAttribute('href') || '', ctx, cookie});
  }
  return out;
}
"""

CAPTCHA_SEL = ("iframe[src*='recaptcha'], iframe[src*='hcaptcha'], iframe[src*='turnstile'], "
               "iframe[src*='captcha'], .g-recaptcha, .h-captcha, .cf-turnstile")

APPLY_RX = re.compile(r"^(easy apply|quick apply|apply( now| online| here| for this (job|role|position|vacancy)|"
                      r" on (the )?(company|employer'?s?) (site|website))?|start (your )?application|i'?m interested|"
                      r"continue (to|with) application)$", re.I)
# Buttons that are never "submit my application": job-board search boxes, alert sign-ups...
NOT_SUBMIT_RX = re.compile(r"search|find jobs|filter|alert|subscribe|newsletter|sign ?up|register|log ?in|sign ?in|"
                           r"create (an )?account|no,? thanks|cookie|accept all|reject all|save job|share", re.I)
NAME_RX = re.compile(r"first.?name|last.?name|surname|family name|forename|given name|full.?name|legal name|"
                     r"^\W*(your )?name\W*\*?\s*$", re.I)
NEXT_RX = re.compile(r"^(next|continue|save (and|&) continue|review( application)?|proceed|next step)\b", re.I)
SUBMIT_RX = re.compile(r"^(submit|send|apply|finish|complete)\b", re.I)
# Data-consent gates shown before the real form (Jobvite, Workday, SmartRecruiters...).
CONSENT_RX = re.compile(r"^(i )?(accept|agree|consent)( (and|&) continue| to continue)?$", re.I)
# Buttons that open a file picker when the site hides its <input type=file>.
UPLOAD_TRIGGER_RX = re.compile(r"^(select|choose( a)? file|browse|upload( (your )?(resume|cv|file|document)s?)?|"
                               r"attach( (your )?(resume|cv|file))?|add (your )?(resume|cv|cover letter))$", re.I)
MENU_UPLOAD_RX = re.compile(r"(upload|attach).{0,15}(computer|device|file)|^(my )?(computer|device)$|^upload$", re.I)
CONFIRM_RX = re.compile(r"thank(s| you) for (applying|your (application|interest|submission))|"
                        r"application (has been |was |is )?(successfully )?(submitted|received|sent|complete)|"
                        r"we('ve| have) received your|successfully (submitted|applied)|you('ve| have) (successfully )?applied|"
                        r"your application (has been|was) (sent|submitted|received)", re.I)


def looks_like_application(fields: list[dict]) -> bool:
    """A real application form asks for your CV or your name. Job-board pages also have
    forms (search boxes, 'email me similar jobs'), and those must never be treated as one."""
    return any(f["kind"] == "file" or NAME_RX.search(f.get("label") or "") or
               re.search(r"first.?name|last.?name|surname|full.?name|resume|\bcv\b", f.get("name") or "", re.I)
               for f in fields)


def extract_fields(frame) -> list[dict]:
    try:
        return frame.evaluate(EXTRACT_JS)
    except Exception:
        return []


def _frame_on_screen(fr) -> bool:
    try:
        box = fr.frame_element().bounding_box()
    except Exception:
        return False
    return bool(box) and box["width"] > 40 and box["height"] > 40 and box["x"] + box["width"] > 0 \
        and box["y"] + box["height"] > 0


def best_frame(page):
    best, best_fields = page.main_frame, []
    for fr in page.frames:
        if fr is not page.main_frame and not _frame_on_screen(fr):
            continue  # hidden/off-screen iframes: captcha widgets, trackers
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
    return next((b for b in btns if _is_control(b) and NEXT_RX.match(b["text"])
                 and not NOT_SUBMIT_RX.search(b["text"])), None)


def find_apply(btns: list[dict]) -> dict | None:
    return next((b for b in btns if APPLY_RX.match(b["text"])), None)


_CO_STOP = {"ltd", "limited", "plc", "llp", "inc", "group", "uk", "the", "and", "co", "company", "solutions",
            "services", "recruitment", "resourcing", "technology", "technologies", "it", "consulting"}


def mentions_job(text: str, title: str, company: str) -> bool:
    """Does this window name the job we mean to apply for? On a job board, a closed
    advert can land on a list of other jobs, and a one-click window there would apply
    you to someone else's job."""
    t = re.sub(r"[^a-z0-9 ]+", " ", (text or "").lower())
    has = lambda w: re.search(rf"\b{re.escape(w)}\b", t) is not None
    words = [w for w in re.findall(r"[a-z0-9]+", (title or "").lower()) if len(w) > 2 or w.isdigit()]
    if words and all(has(w) for w in words):
        return True
    # recruiters post many jobs, so the company alone isn't enough: most of the title must match too
    co = [w for w in re.findall(r"[a-z0-9]+", (company or "").lower()) if w not in _CO_STOP and len(w) > 2]
    return bool(co) and all(has(w) for w in co) and sum(map(has, words)) >= max(1, round(len(words) * 0.75))


def find_submit(btns: list[dict]) -> dict | None:
    ctrl = [b for b in btns if _is_control(b) and not NOT_SUBMIT_RX.search(b["text"])]
    # "Submit application" beats the advert's own "Apply now" button still on the page
    final = [b for b in ctrl if not APPLY_RX.match(b["text"])]
    if any(SUBMIT_RX.match(b["text"]) for b in final) and len(final) < len(ctrl):
        ctrl = final
    return (next((b for b in ctrl if QUICK_SUBMIT_RX.match(b["text"])), None)
            or next((b for b in ctrl if b["type"] == "submit" and SUBMIT_RX.match(b["text"])), None)
            or next((b for b in ctrl if SUBMIT_RX.match(b["text"])), None)
            or next((b for b in ctrl if b["type"] == "submit" and not NEXT_RX.match(b["text"])), None))


def click_button(frame, b: dict):
    """Click, and if a pop-up ("get similar jobs by email"...) is covering the button,
    close it, or follow the link directly."""
    loc = frame.locator(f'[data-ja-btn="{b["i"]}"]').first
    try:
        loc.click(timeout=6000)
        return
    except Exception:
        pass
    href = (b.get("href") or "").strip()
    if b.get("tag") == "a" and href and not href.startswith(("#", "javascript:", "mailto:")):
        from urllib.parse import urljoin
        frame.goto(urljoin(frame.url, href), wait_until="domcontentloaded", timeout=60000)
        return
    try:
        frame.page.keyboard.press("Escape")
        loc.click(timeout=4000)
    except Exception:
        loc.click(timeout=6000, force=True)


def find_consent(btns: list[dict]) -> dict | None:
    """A data-consent button before an application form - never a cookie banner."""
    if find_apply(btns):
        return None  # still on the advert: an "Accept" here is a cookie banner, not a data-consent gate
    return next((b for b in btns if _is_control(b) and CONSENT_RX.match(b["text"]) and not b.get("cookie")
                 and not re.search(r"cookie", b.get("ctx", ""), re.I)), None)


def upload_triggers(btns: list[dict]) -> list[dict]:
    return [b for b in btns if UPLOAD_TRIGGER_RX.match(b["text"])]


def upload_via_chooser(frame, btn: dict, path: str) -> bool:
    """Attach a file through a button that opens the file picker, or a menu with an
    "Upload from computer" item (Jobvite, some Workday/Taleo pages)."""
    page = frame.page
    try:
        with page.expect_file_chooser(timeout=4000) as fc:
            click_button(frame, btn)
        fc.value.set_files(path)
        return True
    except Exception:
        pass
    for b in buttons(frame):
        if b["i"] != btn["i"] and MENU_UPLOAD_RX.search(b["text"]):
            try:
                with page.expect_file_chooser(timeout=4000) as fc:
                    click_button(frame, b)
                fc.value.set_files(path)
                return True
            except Exception:
                continue
    try:
        loc = frame.locator("input[type=file]")
        if loc.count():
            loc.last.set_input_files(path)
            return True
    except Exception:
        pass
    try:
        page.keyboard.press("Escape")
    except Exception:
        pass
    return False


def _same_field(a: dict, b: dict) -> bool:
    return a["kind"] == b["kind"] and a.get("label") == b.get("label") and a.get("name") == b.get("name")


def relocate(frame, f: dict) -> dict:
    """Pages built with Angular/React often re-render after we tag them, so our data-ja
    marker disappears and every fill times out. Re-read the form and find the field again."""
    if frame.locator(f'[data-ja="{f["id"]}"], [data-ja^="{f["id"]}."]').count():
        return f
    for g in extract_fields(frame):
        if _same_field(f, g):
            return g
    return f


_CAPTCHA_VISIBLE_JS = """(sel) => {
  const deepAll = (root, out = []) => {
    for (const e of root.querySelectorAll('*')) {
      if (e.matches(sel)) out.push(e);
      if (e.shadowRoot) deepAll(e.shadowRoot, out);
    }
    return out;
  };
  return deepAll(document).some(el => {
  const src = el.getAttribute('src') || '';
  if (/size=invisible/.test(src) || el.closest('.grecaptcha-badge')) return false;  // background check, not a challenge
  const r = el.getBoundingClientRect(), s = getComputedStyle(el);
  return r.width >= 30 && r.height >= 30 && s.visibility !== 'hidden' && s.display !== 'none' && s.opacity !== '0';
  });
}"""


def has_captcha(page) -> bool:
    """A CAPTCHA you'd have to solve is on screen. Many sites (Reed, Totaljobs...) load an
    invisible reCAPTCHA on every page; that runs in the background and isn't a challenge."""
    for fr in page.frames:
        try:
            if fr.evaluate(_CAPTCHA_VISIBLE_JS, CAPTCHA_SEL):
                return True
        except Exception:
            continue
    return False


BLOCK_RX = re.compile(r"detected suspicious behaviou?r|unusual (traffic|activity|behaviou?r) from your|"
                      r"access (is )?denied|you have been blocked|request (was )?blocked|are you a robot|"
                      r"(verify|confirm) (that )?you are (a )?human|automated (queries|requests)|"
                      r"triggered a security action", re.I)
HUMAN_RX = re.compile(r"you are (a )?human|are you a robot", re.I)
CLOSED_RX = re.compile(r"\b(job|vacancy|position|role|advert) (has (now )?(expired|closed)|is (now )?closed|is no longer "
                       r"(available|open|accepting applications)|you requested was not found)|"
                       r"no longer accepting applications|^\s*job not found\s*$", re.I | re.M)
SIGNED_OUT_RX = re.compile(r"your session has expired", re.I)


def _top_text(page) -> str:
    try:
        return page.inner_text("body")[:3000]
    except Exception:
        return ""


def is_closed(page) -> bool:
    """The advert has gone. Its page often still has a search box, which isn't a form to fill."""
    return CLOSED_RX.search(_top_text(page)) is not None


def signed_out(page) -> bool:
    return SIGNED_OUT_RX.search(_top_text(page)) is not None


def host_in(h: str, hosts) -> bool:
    """h is one of these hosts, or a subdomain of one."""
    return any(h == x or h.endswith("." + x) for x in hosts or [])


def blocked_reason(page) -> str:
    """The site refused the automated browser (Adzuna's 'suspicious behaviour' page etc.)."""
    text = _top_text(page)
    m = BLOCK_RX.search(text)
    return text[max(0, m.start() - 40): m.end() + 40].replace("\n", " ").strip() if m else ""


QUICK_SUBMIT_RX = re.compile(r"^(submit|send|confirm)( my| your)? application$|^(submit|confirm) (and|&) apply$", re.I)


def quick_apply(page, email: str) -> bool:
    """One-click 'apply with your profile' windows (Reed, Totaljobs, CV-Library): no form
    to fill, just your saved details and CV and a 'Submit application' button."""
    if not email:
        return False
    for fr in page.frames:
        btns = buttons(fr)
        if any(_is_control(b) and QUICK_SUBMIT_RX.match(b["text"]) for b in btns):
            try:
                if email.lower() in fr.inner_text("body").lower():
                    return True
            except Exception:
                pass
    return False


def _check(loc, want: bool = True):
    try:
        loc.set_checked(want, timeout=2500)
    except Exception:
        loc.evaluate("(e, want) => { if (e.checked !== want) { (e.labels && e.labels[0] ? e.labels[0] : e).click(); } }", want)


def fill_field(frame, f: dict, plan: dict) -> str:
    """Apply one planned action. Returns a short log string."""
    act, val, kind = plan["action"], plan.get("value"), f["kind"]
    if act in ("skip", "ask") or val is None:
        return "skipped"
    fid = relocate(frame, f)["id"]
    one = lambda sel: frame.locator(f'[data-ja="{sel}"]').first
    if act == "upload":
        one(fid).set_input_files(str(val), timeout=10000)
        return f"uploaded {str(val).split('/')[-1]}"
    if kind in ("select", "multiselect"):
        idx = plan.get("index") if plan.get("index") is not None else best_option(f.get("options", []), val)
        if idx is None:
            raise ValueError(f"no option matching '{val}'")
        one(fid).select_option(index=idx, timeout=10000)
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
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", text.strip())
    if kind == "date" and m:  # dd/mm/yyyy -> yyyy-mm-dd for <input type=date>
        text = f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    if f.get("maxlength"):
        text = text[: f["maxlength"]]
    one(fid).fill(text, timeout=10000)
    return f"filled ({len(text)} chars)"
