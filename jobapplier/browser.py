"""Playwright helpers. Uses a persistent profile folder so you log in to
LinkedIn / Indeed / ATS sites once, by hand, and the tool reuses that session."""
from __future__ import annotations

from contextlib import contextmanager


@contextmanager
def launch(cfg, headless: bool | None = None):
    from playwright.sync_api import sync_playwright

    cfg.browser_profile.mkdir(parents=True, exist_ok=True)
    kw = dict(user_data_dir=str(cfg.browser_profile),
              headless=cfg.get("browser.headless") if headless is None else headless,
              viewport={"width": 1280, "height": 900}, accept_downloads=False)
    if cfg.get("browser.no_sandbox"):
        kw["args"] = ["--no-sandbox"]
    with sync_playwright() as p:
        ctx = None
        attempts = []
        if cfg.get("browser.executable_path"):
            attempts.append({"executable_path": cfg.get("browser.executable_path")})
        if cfg.get("browser.channel"):
            attempts.append({"channel": cfg.get("browser.channel")})
        attempts.append({})  # Playwright's bundled Chromium
        err = None
        for extra in attempts:
            try:
                ctx = p.chromium.launch_persistent_context(**kw, **extra)
                break
            except Exception as e:
                err = e
        if ctx is None:
            raise RuntimeError(f"Could not start a browser: {err}\n"
                               "Run `playwright install chromium` or set browser.executable_path.")
        try:
            yield ctx
        finally:
            ctx.close()


def page_html(url: str, cfg, wait_ms: int = 2500) -> str:
    with launch(cfg) as ctx:
        page = ctx.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(wait_ms)
        return page.content()
