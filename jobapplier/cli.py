"""Command line: `jobapplier <command>` (or `python -m jobapplier <command>`)."""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from .config import Config

TEMPLATES = Path(__file__).parent / "templates"


def _app(args):
    from .pipeline import App
    cfg = Config.load(args.home)
    if getattr(args, "headless", False):
        cfg.set("browser.headless", True)
    for f in (cfg.cv_path,):
        if not f.exists() and args.cmd not in ("init",):
            sys.exit(f"No {f.name} in {cfg.home}. Run `jobapplier init` first.")
    return App(cfg)


def ask_in_terminal(field: dict) -> str | None:
    print(f"\n  ? The form asks: {field.get('label') or field['id']}"
          f"{' (required)' if field.get('required') else ''}")
    opts = field.get("options") or []
    for i, o in enumerate(opts):
        print(f"     {i + 1}. {o.get('label')}")
    ans = input("    Your answer (number/text, Enter to leave blank): ").strip()
    if ans.isdigit() and opts and 1 <= int(ans) <= len(opts):
        return opts[int(ans) - 1].get("label")
    return ans or None


def cmd_init(args):
    home = Path(args.home or ".").resolve()
    home.mkdir(parents=True, exist_ok=True)
    for name in ("config.toml", "cv.master.json", "answers.json"):
        dst = home / name
        if dst.exists() and not args.force:
            print(f"  kept existing {name}")
        else:
            shutil.copy(TEMPLATES / name, dst)
            print(f"  created {name}")
    print(f"\nWorkspace ready in {home}\nNext: edit cv.master.json, answers.json and config.toml, "
          "then run `jobapplier login` and `jobapplier run`.")


def cmd_login(args):
    from .browser import launch
    cfg = Config.load(args.home)
    with launch(cfg, headless=False) as ctx:
        for url in args.urls or ["https://www.reed.co.uk/"]:
            ctx.new_page().goto(url)
        input("Log in to each site in the browser window (tick 'keep me signed in' where offered), "
              "then press Enter HERE to save your sign-ins - don't close the browser window yourself... ")
    print("Sign-ins saved.")


def cmd_fetch(args):
    _app(args).fetch()


def cmd_add(args):
    app = _app(args)
    urls = list(args.urls)
    if args.file:
        urls += [u.strip() for u in Path(args.file).read_text().splitlines() if u.strip() and not u.startswith("#")]
    for u in urls:
        try:
            app.add_url(u, browser=not args.no_browser)
        except Exception as e:
            print(f"  ! {u}: {e}")


def cmd_add_text(args):
    text = Path(args.file).read_text("utf-8") if args.file != "-" else sys.stdin.read()
    _app(args).add_text(text, args.title, args.company, args.url or "", args.location or "")


def cmd_match(args):
    _app(args).match(rescore=args.rescore)


def cmd_tailor(args):
    app = _app(args)
    ids = args.ids or [r["id"] for r in app.db.list("matched")]
    if not ids:
        print("Nothing to tailor (no matched jobs).")
    for jid in ids:
        try:
            d = app.tailor(jid)
            rep = app.db.get(jid)["tailoring"]
            rep = json.loads(rep) if rep else {}
            warn = len(rep.get("warnings", [])) + len(rep.get("replaced_bullets", []))
            print(f"  ✓ [{jid[:8]}] -> {d}" + (f"  ({warn} item(s) auto-corrected, see review)" if warn else ""))
        except Exception as e:
            print(f"  ! [{jid}] {e}")


def cmd_run(args):
    app = _app(args)
    print("Fetching jobs...")
    app.fetch()
    print("Scoring...")
    app.match()
    print("Tailoring CVs...")
    args.ids = []
    cmd_tailor(args)
    print("\nDone. Next: `jobapplier review`, then `jobapplier apply`.")


def _print_job(app, row, full=False):
    job = app.db.job(row)
    m = json.loads(row["match"]) if row["match"] else {}
    t = json.loads(row["tailoring"]) if row["tailoring"] else {}
    print("=" * 78)
    print(f"[{row['id']}] {job.title} @ {job.company}  ({job.location})  score={row['score']}")
    print(f"  {job.url}")
    if job.salary:
        print(f"  Salary: {job.salary}")
    if m:
        print(f"  Fit: {m.get('summary', '')}")
        if m.get("must_haves_missing"):
            print(f"  Missing: {', '.join(m['must_haves_missing'])}")
    if t:
        reqs = t.get("requirements") or []
        if reqs:
            got = [r for r in reqs if r["covered"]]
            print(f"  Requirements covered: {len(got)}/{len(reqs)}  "
                  f"(must-haves {sum(r['covered'] for r in reqs if r['must_have'])}/{sum(r['must_have'] for r in reqs)})")
        if t.get("gaps"):
            print(f"  Gaps (not claimed on CV): {', '.join(t['gaps'])}")
        for w in t.get("warnings", []):
            print(f"  ⚠ {w}")
        for r in t.get("replaced_bullets", []):
            print(f"  ⚠ reverted invented detail {r['unsupported']} in {r['where']}")
        if t.get("dropped_skills"):
            print(f"  ⚠ dropped skills not on master CV: {', '.join(t['dropped_skills'])}")
    if row["out_dir"]:
        print(f"  Files: {row['out_dir']}")
    if full:
        print("\n" + job.description[:3000])


def cmd_review(args):
    app = _app(args)
    rows = app.db.list("tailored")
    if not rows:
        print("Nothing waiting for review.")
    for row in rows:
        _print_job(app, row)
        while True:
            c = input("  [a]pprove  [r]eject  [s]kip for now  [o]pen files  [d]escription  [q]uit > ").strip().lower()
            if c == "o":
                import subprocess, platform
                opener = {"Darwin": "open", "Windows": "explorer"}.get(platform.system(), "xdg-open")
                subprocess.Popen([opener, row["out_dir"]])
            elif c == "d":
                print(app.db.job(row).description[:4000])
            elif c in ("a", "r", "s", "q"):
                break
        if c == "q":
            return
        if c == "a":
            app.db.set(row["id"], status="approved")
        elif c == "r":
            app.db.set(row["id"], status="rejected")


def cmd_apply(args):
    import time
    app = _app(args)
    ids = args.ids or [r["id"] for r in app.db.list("approved")]
    submit = args.submit or app.cfg.get("apply.mode") == "auto"
    if not ids:
        print("No approved jobs. Run `jobapplier review` first.")
    for n, jid in enumerate(ids):
        row = app.db.get(jid)
        print(f"\n→ [{row['id'][:8]}] {row['title']} @ {row['company']}")
        try:
            res = app.apply(jid, submit=submit, ask=ask_in_terminal, interactive=sys.stdin.isatty())
        except Exception as e:
            print(f"  ! {e}")
            if "cap" in str(e):
                break
            continue
        print(f"  result: {res.status}" + (f" — {'; '.join(res.notes)}" if res.notes else ""))
        if n < len(ids) - 1 and res.status == "submitted":
            from .applier import polite_delay
            polite_delay(app.cfg)


def cmd_autopilot(args):
    app = _app(args)
    app.cfg.set("apply.mode", "auto")
    urls = []
    f = Path(args.urls_file) if args.urls_file else app.cfg.home / "urls.txt"
    if f.exists():
        urls = [u.strip() for u in f.read_text().splitlines() if u.strip() and not u.startswith("#")]
    s = app.autopilot(urls)
    print(f"\nSubmitted {len(s['submitted'])} application(s):")
    for x in s["submitted"]:
        print(f"  ✓ {x}")
    if s["not_submitted"]:
        print(f"\nCouldn't submit {len(s['not_submitted'])} (finish these by hand):")
        for x in s["not_submitted"]:
            print(f"  · {x}")
    if s.get("emailed"):
        print(f"\nEmailed your CV to {len(s['emailed'])}:")
        for x in s["emailed"]:
            print(f"  ✉ {x}")
    for e in s["errors"]:
        print(f"  ! {e}")
    print(f"\nReport: {s['report']}")
    if f.exists() and urls and args.clear_urls:
        f.write_text("")


def cmd_outreach(args):
    from .outreach import Outreach
    app = _app(args)
    s = Outreach(app).run(send=args.send, limit=args.limit)
    if not args.send:
        print(f"{s['waiting']} email(s) ready. Check them in {s['preview']}")
        print("Nothing was sent. To send: set outreach.enabled = true in config.toml, then run "
              "`jobapplier outreach --send`.")
        return
    print(f"Sent {len(s['sent'])} email(s):")
    for x in s["sent"]:
        print(f"  ✉ {x}")
    for x in s["failed"]:
        print(f"  ! {x}")
    left = s["waiting"] - len(s["sent"]) - len(s["failed"])
    if left > 0:
        print(f"{left} more wait for tomorrow (daily cap outreach.daily_cap).")


def cmd_todo(args):
    from . import todo
    app = _app(args)
    path, n = todo.write(app, min_score=args.min_score, days=args.days)
    print(f"{n} job(s) to finish by hand, best first: {path}")
    if n and not args.no_open:
        import webbrowser
        webbrowser.open(path.as_uri())


def cmd_tracker(args):
    app = _app(args)
    if not app.cfg.get("tracker.url"):
        sys.exit("No job tracker set: add its address under [tracker] in config.toml.")
    if app.sync_tracker() == 0:
        print("The job tracker is up to date.")


def cmd_done(args):
    app = _app(args)
    for jid in args.ids:
        try:
            if args.closed:
                row = app.db.get(jid)
                if not row:
                    raise ValueError(f"no job with id {jid}")
                app.db.set(row["id"], status="closed")
                print(f"closed: {row['title']} @ {row['company']}")
            else:
                job = app.done_by_hand(jid)
                print(f"applied: {job.title} @ {job.company}")
        except ValueError as e:
            print(f"  ! {e}")


def cmd_doctor(args):
    """Check the model backend is ready."""
    from .llm import OllamaLLM, make_llm
    cfg = Config.load(args.home)
    llm = make_llm(cfg)
    if isinstance(llm, OllamaLLM):
        try:
            have = llm.models()
        except Exception as e:
            sys.exit(f"✗ Ollama isn't running at {llm.url}. Start the Ollama app (or `ollama serve`). [{e}]")
        if llm.model not in have and not any(h.startswith(llm.model + ":") for h in have):
            sys.exit(f"✗ Model '{llm.model}' not downloaded. Run: ollama pull {llm.model}\n  You have: {have or 'none'}")
        print(f"✓ Ollama running, model {llm.model} ready")
    else:
        import os
        if not os.environ.get("ANTHROPIC_API_KEY"):
            sys.exit("✗ ANTHROPIC_API_KEY is not set")
        print(f"✓ Claude API key set, model {llm.model}")
    print("Testing a reply...")
    print("  ->", str(llm.json("You answer in JSON.", 'Return {"ok": true}', max_tokens=50)))
    for f in (cfg.cv_path, cfg.answers_path, cfg.home / "config.toml"):
        print(("✓ " if f.exists() else "✗ missing ") + str(f))


def cmd_list(args):
    app = _app(args)
    rows = app.db.list(args.status) if args.status else app.db.list()
    print(f"{'ID':9} {'STATUS':13} {'SCORE':>5}  TITLE @ COMPANY")
    for r in rows:
        sc = f"{r['score']:.0f}" if r["score"] is not None else "-"
        print(f"{r['id'][:8]:9} {r['status']:13} {sc:>5}  {r['title'][:45]} @ {r['company'][:25]}")
    print("\n" + "  ".join(f"{k}: {v}" for k, v in app.db.counts().items()))


def cmd_show(args):
    app = _app(args)
    _print_job(app, app.db.get(args.id), full=True)


def cmd_status(args):
    app = _app(args)
    app.db.set(app.db.get(args.id)["id"], status=args.status)
    print("ok")


def main(argv=None):
    p = argparse.ArgumentParser(prog="jobapplier", description="Find jobs, tailor CVs, apply.")
    p.add_argument("--home", help="workspace folder (default: current folder or $JOBAPPLIER_HOME)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="create config.toml, cv.master.json, answers.json")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_init)

    s = sub.add_parser("login", help="open the browser so you can log in to job sites once")
    s.add_argument("urls", nargs="*")
    s.set_defaults(fn=cmd_login)

    sub.add_parser("fetch", help="search job APIs/boards for new jobs").set_defaults(fn=cmd_fetch)

    s = sub.add_parser("add", help="add job(s) by URL - LinkedIn, Indeed, any careers page")
    s.add_argument("urls", nargs="*")
    s.add_argument("--file", help="text file with one URL per line")
    s.add_argument("--no-browser", action="store_true", help="don't fall back to the browser")
    s.set_defaults(fn=cmd_add)

    s = sub.add_parser("add-text", help="add a job from a pasted description")
    s.add_argument("file", help="text file, or - for stdin")
    s.add_argument("--title", required=True)
    s.add_argument("--company", required=True)
    s.add_argument("--url")
    s.add_argument("--location")
    s.set_defaults(fn=cmd_add_text)

    s = sub.add_parser("match", help="score new jobs against your CV")
    s.add_argument("--rescore", action="store_true")
    s.set_defaults(fn=cmd_match)

    s = sub.add_parser("tailor", help="make tailored CV + cover letter (default: all matched)")
    s.add_argument("ids", nargs="*")
    s.set_defaults(fn=cmd_tailor)

    sub.add_parser("run", help="fetch + match + tailor in one go").set_defaults(fn=cmd_run)
    sub.add_parser("review", help="approve/reject tailored applications").set_defaults(fn=cmd_review)

    s = sub.add_parser("autopilot", help="find, tailor and SUBMIT applications with no review")
    s.add_argument("--urls-file", help="extra job links (default: urls.txt in the workspace)")
    s.add_argument("--clear-urls", action="store_true", help="empty the urls file after use")
    s.add_argument("--headless", action="store_true")
    s.set_defaults(fn=cmd_autopilot)

    s = sub.add_parser("outreach", help="email your CV to companies/recruiters that invite CVs by email")
    s.add_argument("--send", action="store_true", help="really send (default: only write a preview)")
    s.add_argument("--limit", type=int, help="send at most this many now")
    s.set_defaults(fn=cmd_outreach)

    s = sub.add_parser("apply", help="fill in applications for approved jobs")
    s.add_argument("ids", nargs="*")
    s.add_argument("--submit", action="store_true",
                   help="allow auto-submit on trusted ATS hosts when every check passes")
    s.add_argument("--headless", action="store_true")
    s.set_defaults(fn=cmd_apply)

    s = sub.add_parser("todo", help="list the best jobs that need you to apply by hand, as a web page")
    s.add_argument("--min-score", type=float, default=65)
    s.add_argument("--days", type=int, default=14, help="only jobs found in the last this many days")
    s.add_argument("--no-open", action="store_true", help="write the page without opening it")
    s.set_defaults(fn=cmd_todo)

    sub.add_parser("tracker", help="send the job tracker any applications it missed while it was off"
                   ).set_defaults(fn=cmd_tracker)

    s = sub.add_parser("done", help="record job(s) you applied to by hand")
    s.add_argument("ids", nargs="+")
    s.add_argument("--closed", action="store_true", help="the job had closed, so you didn't apply")
    s.set_defaults(fn=cmd_done)

    sub.add_parser("doctor", help="check the AI model (Ollama or Claude) and your files are ready").set_defaults(fn=cmd_doctor)

    s = sub.add_parser("list", help="list jobs")
    s.add_argument("--status")
    s.set_defaults(fn=cmd_list)

    s = sub.add_parser("show", help="show one job")
    s.add_argument("id")
    s.set_defaults(fn=cmd_show)

    s = sub.add_parser("set-status", help="manually set a job's status")
    s.add_argument("id")
    s.add_argument("status")
    s.set_defaults(fn=cmd_status)

    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
