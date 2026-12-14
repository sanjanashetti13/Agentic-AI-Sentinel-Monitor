"""Playwright fallback for JavaScript pages. No clicks, login, or CAPTCHA bypass.

A saved sign-in can be supplied as a Playwright ``storage_state`` (cookies
and local storage the user created by signing in themselves). Sentinel only
reuses that state; it never types credentials.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from app.tools.http_identity import ACCEPT_LANGUAGE

# After the DOM is ready, wait for network activity to settle so client
# rendered content is present. Pages that never go idle (live feeds, ads)
# stop waiting after this cap and the current DOM is read.
SETTLE_CAP_MS = 6000
MIN_SETTLE_MS = 800


def render_page_with_playwright(
    url: str,
    timeout_seconds: float,
    *,
    storage_state: dict[str, Any] | None = None,
    on_state: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[int, str, str]:
    from playwright.sync_api import TimeoutError as PlaywrightTimeout
    from playwright.sync_api import sync_playwright

    timeout_ms = max(1000, int(timeout_seconds * 1000))
    settle_ms = max(MIN_SETTLE_MS, min(SETTLE_CAP_MS, timeout_ms // 3))
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            # Playwright's own headless user agent is kept on purpose.
            options: dict[str, Any] = {
                "locale": "en-US",
                "extra_http_headers": {"Accept-Language": ACCEPT_LANGUAGE},
                "viewport": {"width": 1366, "height": 900},
            }
            if storage_state is not None:
                options["storage_state"] = storage_state
            context = browser.new_context(**options)
            page = context.new_page()
            response = page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
            try:
                page.wait_for_load_state("networkidle", timeout=settle_ms)
            except PlaywrightTimeout:
                pass
            page.wait_for_timeout(400)
            html = page.content()
            final_url = page.url or url
            status = response.status if response is not None else 200
            if on_state is not None:
                # Sites rotate session cookies; saving them back keeps the
                # user's sign-in alive between checks.
                on_state(context.storage_state())
            return status, html, final_url
        finally:
            browser.close()
