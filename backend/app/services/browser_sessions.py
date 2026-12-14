"""Saved sign-ins: the user signs in once, Sentinel reuses the session.

Sentinel never types a password, never solves a CAPTCHA or OTP, and never
automates a Google or Microsoft sign-in. The person signs in themselves in
a visible browser window (or imports cookies exported from their own
browser). Sentinel keeps only the resulting cookies and local storage,
encrypted, and opens monitored pages with them.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from app.integrations.tokens import decrypt_secret, encrypt_secret
from app.services.session_identity import extract_account
from app.storage.database import MonitorStore

logger = logging.getLogger("sentinel.sessions")

CAPTURE_TIMEOUT_SECONDS = 600
SNAPSHOT_INTERVAL_SECONDS = 0.5
FINISH_WAIT_SECONDS = 20.0

ACTIVE = "active"
EXPIRED = "expired"
CAPTURING = "capturing"
VERIFYING = "verifying"


class SessionError(Exception):
    """A saved sign-in could not be created or used. Safe for API consumers."""

    def __init__(self, code: str, message: str, http_status: int = 400) -> None:
        self.code = code
        self.message = message
        self.http_status = http_status
        super().__init__(message)


# ---- Encryption -------------------------------------------------------------


def encrypt_state(state: dict[str, Any]) -> str:
    return encrypt_secret(json.dumps(state, separators=(",", ":"), sort_keys=True))


def decrypt_state(blob: str | None) -> dict[str, Any]:
    if not blob:
        return {"cookies": [], "origins": []}
    state = json.loads(decrypt_secret(blob))
    if not isinstance(state, dict):
        return {"cookies": [], "origins": []}
    state.setdefault("cookies", [])
    state.setdefault("origins", [])
    return state


def state_is_empty(state: dict[str, Any] | None) -> bool:
    if not state:
        return True
    return not state.get("cookies") and not any(
        origin.get("localStorage") for origin in state.get("origins") or []
    )


def site_origin(url: str) -> str:
    parsed = urlparse(url or "")
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise SessionError("invalid_url", "Enter the http:// or https:// address of the page to sign in to.")
    from app.security import UnsafeUrl, check_target_url

    try:
        check_target_url(url)
    except UnsafeUrl as exc:
        raise SessionError("blocked_url", str(exc)) from None
    return f"{parsed.scheme}://{parsed.netloc.lower()}"


def public_session(store: MonitorStore, session: dict[str, Any]) -> dict[str, Any]:
    """The API view of a saved sign-in. Cookie names and values are never included."""
    try:
        state = decrypt_state(session.get("state_blob"))
        cookie_count = len(state.get("cookies") or [])
    except Exception:
        cookie_count = 0
    return {
        "id": session["id"],
        "label": session["label"],
        "site_origin": session["site_origin"],
        "start_url": session["start_url"],
        "status": session["status"],
        "message": session.get("message"),
        "created_at": session["created_at"],
        "last_used_at": session.get("last_used_at"),
        "last_refreshed_at": session.get("last_refreshed_at"),
        "expired_at": session.get("expired_at"),
        "account": session.get("account"),
        "page_title": session.get("page_title"),
        "verified_at": session.get("verified_at"),
        "signed_in_confirmed": session.get("confirmed"),
        "cookie_count": cookie_count,
        "monitor_count": len(store.monitors_using_session(session["id"])),
        "window_open": is_capturing(session["id"]),
    }


# ---- Cookie file import -----------------------------------------------------

_SAME_SITE = {
    "lax": "Lax",
    "strict": "Strict",
    "none": "None",
    "no_restriction": "None",
    "unspecified": "Lax",
}


def _playwright_cookie(raw: dict[str, Any], default_domain: str) -> dict[str, Any] | None:
    name = raw.get("name")
    value = raw.get("value")
    if not isinstance(name, str) or not name or value is None:
        return None
    domain = str(raw.get("domain") or default_domain).strip()
    if not domain:
        return None
    expires = raw.get("expires", raw.get("expirationDate", raw.get("expiry", -1)))
    try:
        expires_value = float(expires) if expires not in (None, "", "Session") else -1
    except (TypeError, ValueError):
        expires_value = -1
    if raw.get("session") is True:
        expires_value = -1
    same_site = _SAME_SITE.get(str(raw.get("sameSite") or "lax").strip().lower(), "Lax")
    secure = bool(raw.get("secure", False))
    if same_site == "None" and not secure:
        same_site = "Lax"  # browsers reject SameSite=None without Secure
    return {
        "name": name,
        "value": str(value),
        "domain": domain,
        "path": str(raw.get("path") or "/"),
        "expires": expires_value,
        "httpOnly": bool(raw.get("httpOnly", raw.get("httponly", False))),
        "secure": secure,
        "sameSite": same_site,
    }


def _netscape_cookies(text: str) -> list[dict[str, Any]]:
    cookies: list[dict[str, Any]] = []
    for line in text.splitlines():
        http_only = False
        if line.startswith("#HttpOnly_"):
            http_only = True
            line = line[len("#HttpOnly_"):]
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.rstrip("\n").split("\t")
        if len(parts) < 7:
            continue
        domain, _subdomains, path, secure, expires, name, value = parts[:7]
        cookie = _playwright_cookie(
            {
                "domain": domain,
                "path": path,
                "secure": secure.upper() == "TRUE",
                "expires": int(expires) if expires.strip().lstrip("-").isdigit() and int(expires) > 0 else -1,
                "name": name,
                "value": value,
                "httpOnly": http_only,
            },
            domain,
        )
        if cookie:
            cookies.append(cookie)
    return cookies


def parse_cookie_file(content: str, url: str) -> dict[str, Any]:
    """Turn an exported cookie file into a Playwright storage_state.

    Accepts the Netscape cookies.txt format, a JSON array of cookies (the
    format browser cookie-export extensions produce), or a Playwright
    storage_state JSON object.
    """
    text = (content or "").strip()
    if not text:
        raise SessionError("empty_cookie_file", "The cookie file is empty.")
    default_domain = urlparse(url).hostname or ""
    cookies: list[dict[str, Any]] = []
    origins: list[dict[str, Any]] = []
    if text[0] in "[{":
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise SessionError("invalid_cookie_file", "The cookie file is not valid JSON.") from exc
        raw_cookies = parsed.get("cookies") if isinstance(parsed, dict) else parsed
        if isinstance(parsed, dict) and isinstance(parsed.get("origins"), list):
            origins = parsed["origins"]
        if not isinstance(raw_cookies, list):
            raise SessionError("invalid_cookie_file", "The JSON file does not contain a list of cookies.")
        for raw in raw_cookies:
            if isinstance(raw, dict):
                cookie = _playwright_cookie(raw, default_domain)
                if cookie:
                    cookies.append(cookie)
    else:
        cookies = _netscape_cookies(text)
    if not cookies and not origins:
        raise SessionError("invalid_cookie_file", "No cookies were found in the file.")
    return {"cookies": cookies, "origins": origins}


# ---- Sign-in window ----------------------------------------------------------

# A driver opens a page for the person to sign in, publishes snapshots of the
# browser state, and returns "done", "closed", or "timeout". The default one
# opens a visible Chromium window; tests supply a fake.
Driver = Callable[
    [str, dict[str, Any] | None, threading.Event, Callable[[dict[str, Any]], None], float],
    str,
]


def playwright_window_driver(
    url: str,
    initial_state: dict[str, Any] | None,
    stop: threading.Event,
    publish: Callable[[dict[str, Any]], None],
    deadline: float,
) -> str:
    """Open a visible browser window and wait while the person signs in.

    Nothing is clicked or typed by Sentinel. The window stays until the
    person presses "I've signed in" in Sentinel, closes the window, or the
    deadline passes.
    """
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=False)
        try:
            options: dict[str, Any] = {"viewport": None}
            if initial_state and not state_is_empty(initial_state):
                options["storage_state"] = initial_state
            context = browser.new_context(**options)
            page = context.new_page()
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
            except PlaywrightError:
                pass  # The person can still navigate; a slow page is not fatal.
            outcome = "done"
            while True:
                if stop.is_set():
                    outcome = "done"
                    break
                if time.monotonic() >= deadline:
                    outcome = "timeout"
                    break
                try:
                    if not browser.is_connected() or not context.pages:
                        outcome = "closed"
                        break
                    publish(context.storage_state())
                except PlaywrightError:
                    outcome = "closed"
                    break
                stop.wait(SNAPSHOT_INTERVAL_SECONDS)
            try:
                publish(context.storage_state())
            except PlaywrightError:
                pass
            return outcome
        finally:
            try:
                browser.close()
            except Exception:
                pass


def default_window_driver(
    url: str,
    initial_state: dict[str, Any] | None,
    stop: threading.Event,
    publish: Callable[[dict[str, Any]], None],
    deadline: float,
) -> str:
    """Prefer the browser installed on this computer; fall back to Playwright's.

    Set SIGN_IN_BROWSER to "chrome", "edge" or "chromium" to choose. Sites that
    refuse to sign in inside an automated browser accept the installed one.
    """
    from app.services import own_browser

    found = own_browser.find_browser(os.environ.get("SIGN_IN_BROWSER", "auto"))
    if found is not None:
        name, executable = found
        try:
            return own_browser.own_browser_driver(executable, url, initial_state, stop, publish, deadline)
        except RuntimeError as exc:
            logger.warning("[Sessions] Could not use installed %s (%s); using Chromium.", name, exc)
    return playwright_window_driver(url, initial_state, stop, publish, deadline)


# ---- Checking that a sign-in really works -----------------------------------------


@dataclass
class VerifyResult:
    ok: bool
    account: str | None = None
    page_title: str | None = None
    message: str | None = None
    code: str | None = None
    state: dict[str, Any] | None = None
    # True: signed in. False: looks signed out. None: cannot tell.
    confirmed: bool | None = None


# A button or link whose whole text is a sign-in prompt. Signed-in pages do
# not carry one; a signed-out visit to the same page does.
_SIGN_IN_PROMPT = re.compile(r">\s*(?:sign\s*in|log\s*in|login|sign\s*up)\s*<", re.IGNORECASE)

LOOKS_SIGNED_OUT = (
    "Sentinel opened {url} with this sign-in, but the page still shows a Sign in "
    "button, exactly as it does for a signed-out visitor, so you do not appear to be "
    "signed in. If you tried to sign in with Google, Google may have refused the "
    "sign-in inside Sentinel's window. Sign in with your normal browser, export that "
    "site's cookies and use Import cookies instead."
)
CANNOT_TELL = (
    "The page opens with this sign-in, but it looks the same for everyone, so "
    "Sentinel cannot confirm you are signed in."
)


def _prompt_count(html: str | None) -> int:
    return len(_SIGN_IN_PROMPT.findall(html or ""))


Verifier = Callable[[dict[str, Any], str], VerifyResult]


def _failure_message(code: str, detail: str, url: str) -> str:
    where = urlparse(url).netloc or url
    if code in {"login_required", "authentication_required"}:
        return (
            f"Sentinel opened {url} with the captured sign-in, but {where} asked it to "
            "sign in again. Sign in, wait until you can see your own page, then press "
            "\"I've signed in\"."
        )
    if code == "access_denied":
        return (
            f"{where} refused Sentinel's visit with the captured sign-in. If you signed "
            "in with Google, export your cookies from your normal browser and use "
            "Import cookies instead."
        )
    if code in {"captcha_required", "otp_required"}:
        return (
            f"{where} showed a bot check or a one-time-code prompt when Sentinel visited. "
            "Sentinel will not solve it. Finish it in the sign-in window, then press "
            "\"I've signed in\"."
        )
    if code == "paywall":
        return f"{where} showed a paywall instead of your content, so the sign-in is not enough to read it."
    return f"Sentinel could not open {url} to confirm the sign-in: {detail}"


def verify_session(
    state: dict[str, Any],
    url: str,
    *,
    renderer: Callable[..., tuple[int, str, str]] | None = None,
) -> VerifyResult:
    """Open the page with the saved sign-in, exactly as a real check would.

    Uses the same login-wall and sign-in-redirect detection as monitoring, so
    "verified" means a later check will see the person's own page, not a
    sign-in page. Also reads which account the page says it is.
    """
    from app.tools.browser_fetch import render_page_with_playwright
    from app.tools.errors import WebpageToolError
    from app.tools.web_monitor import render_webpage

    base = renderer or render_page_with_playwright
    seen: dict[str, Any] = {}

    def capture_page(page_url, timeout, *, storage_state=None, on_state=None):
        status, html, final = base(page_url, timeout, storage_state=storage_state, on_state=on_state)
        seen["html"] = html
        return status, html, final

    try:
        observation = render_webpage(
            url,
            render_page=capture_page,
            storage_state=state,
            on_state=lambda new_state: seen.__setitem__("state", new_state),
        )
    except WebpageToolError as exc:
        return VerifyResult(False, code=exc.code, message=_failure_message(exc.code, exc.message, url))
    except Exception as exc:  # noqa: BLE001 - reported to the person
        return VerifyResult(
            False,
            code="unexpected",
            message=f"Sentinel could not open {url} to confirm the sign-in ({type(exc).__name__}). "
            "Press Check sign-in to try again.",
        )
    account = extract_account(seen.get("html"), observation.text)
    confirmed = _confirm_signed_in(url, base, seen.get("html"), account)
    return VerifyResult(
        True,
        account=account,
        page_title=observation.title,
        state=seen.get("state"),
        confirmed=confirmed,
    )


def _confirm_signed_in(
    url: str,
    renderer: Callable[..., tuple[int, str, str]],
    session_html: str | None,
    account: str | None,
) -> bool | None:
    """Is the person really signed in, or does the page just open for anyone?

    A page can open fine without a sign-in (a public site), so "it opened"
    proves nothing. Compare with a visit that has no sign-in at all:
      - blocked for a signed-out visitor, but open with the session: signed in
      - the signed-out page has a Sign in button and the session's does not:
        signed in
      - both have the Sign in button: the session did nothing, so not signed in
      - no Sign in button anywhere: cannot tell
    """
    from app.tools.errors import WebpageToolError
    from app.tools.web_monitor import render_webpage

    if account:
        return True
    probe: dict[str, str] = {}

    def capture_signed_out(page_url, timeout, **_ignored):
        status, html, final = renderer(page_url, timeout)
        probe["html"] = html
        return status, html, final

    try:
        render_webpage(url, render_page=capture_signed_out)
    except WebpageToolError as exc:
        if exc.code in {"login_required", "authentication_required"}:
            return True  # it needs a sign-in, and the saved one got through
        return None
    except Exception:  # noqa: BLE001 - a failed comparison is "cannot tell"
        return None
    if _prompt_count(probe.get("html")) == 0:
        return None
    return True if _prompt_count(session_html) == 0 else False


def apply_verification(store: MonitorStore, session_id: str, result: VerifyResult) -> dict[str, Any] | None:
    now = datetime.now(timezone.utc)
    if result.ok:
        session = store.get_browser_session(session_id)
        url = session["start_url"] if session else ""
        looks_signed_out = result.confirmed is False
        updates: dict[str, Any] = {
            # A page that opens but looks signed out means the sign-in did not
            # take. It is reported as needing a sign-in, never as "Signed in".
            "status": EXPIRED if looks_signed_out else ACTIVE,
            "message": (
                LOOKS_SIGNED_OUT.format(url=url)
                if looks_signed_out
                else (CANNOT_TELL if result.confirmed is None else None)
            ),
            "account": result.account,
            "page_title": result.page_title,
            "verified_at": now,
            "confirmed": None if result.confirmed is None else int(result.confirmed),
            "expired_at": now if looks_signed_out else None,
            "last_refreshed_at": now,
        }
        if result.state and not state_is_empty(result.state):
            updates["state_blob"] = encrypt_state(result.state)
        return store.update_browser_session(session_id, **updates)
    return store.update_browser_session(
        session_id,
        status=EXPIRED,
        message=result.message or "The sign-in could not be confirmed.",
        expired_at=now,
    )


_verifying: set[str] = set()
_verifying_lock = threading.Lock()


def _verify_and_apply(
    store: MonitorStore,
    session_id: str,
    url: str,
    state: dict[str, Any],
    verifier: Verifier | None,
) -> None:
    try:
        result = (verifier or verify_session)(state, url)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Sessions] Sign-in check failed: %s", type(exc).__name__)
        result = VerifyResult(
            False,
            code="unexpected",
            message=f"The sign-in could not be checked ({type(exc).__name__}). Press Check sign-in to try again.",
        )
    apply_verification(store, session_id, result)


def start_verification(
    store: MonitorStore,
    session_id: str,
    *,
    verifier: Verifier | None = None,
) -> None:
    """Check a saved sign-in in the background (imports and "Check sign-in")."""
    session = store.get_browser_session(session_id)
    if session is None:
        raise SessionError("session_missing", "That saved sign-in was removed.", http_status=404)
    try:
        state = decrypt_state(session["state_blob"])
    except Exception:
        state = None
    if state_is_empty(state):
        raise SessionError(
            "no_cookies",
            "There is nothing to check yet. Sign in first, or import a cookies file.",
        )
    with _verifying_lock:
        if session_id in _verifying:
            return
        _verifying.add(session_id)
    store.update_browser_session(session_id, status=VERIFYING, message=None)

    def run() -> None:
        try:
            _verify_and_apply(store, session_id, session["start_url"], state or {}, verifier)
        finally:
            with _verifying_lock:
                _verifying.discard(session_id)

    threading.Thread(target=run, name=f"verify-{session_id[:8]}", daemon=True).start()


# ---- Sign-in window state ---------------------------------------------------------------


@dataclass
class _Capture:
    session_id: str
    stop: threading.Event = field(default_factory=threading.Event)
    window_done: threading.Event = field(default_factory=threading.Event)
    finished: threading.Event = field(default_factory=threading.Event)
    latest: dict[str, Any] | None = None
    outcome: str | None = None
    error: str | None = None
    thread: threading.Thread | None = None


_captures: dict[str, _Capture] = {}
_captures_lock = threading.Lock()


def is_capturing(session_id: str) -> bool:
    """True while the sign-in window is open."""
    with _captures_lock:
        capture = _captures.get(session_id)
    return capture is not None and not capture.window_done.is_set()


def _finish_window(store: MonitorStore, capture: _Capture) -> dict[str, Any] | None:
    """Store what the window captured, once it ends.

    Returns the captured state when there is something to check, else None
    (the sign-in is marked as needing the person's attention instead).
    """
    now = datetime.now(timezone.utc)
    state = capture.latest
    problem: str | None = None
    if capture.error:
        problem = f"The sign-in window could not be opened: {capture.error}"
    elif capture.outcome == "timeout":
        problem = "The sign-in window timed out before \"I've signed in\" was pressed."
    elif state_is_empty(state):
        problem = "No sign-in was captured. Open the window again and sign in before finishing."
    if problem is not None:
        store.update_browser_session(
            capture.session_id, status=EXPIRED, message=problem, expired_at=now
        )
        return None
    # Saved, but not trusted yet: the next step opens the page with it.
    store.update_browser_session(
        capture.session_id,
        state_blob=encrypt_state(state or {}),
        status=VERIFYING,
        message=None,
    )
    return state


def start_capture(
    store: MonitorStore,
    session_id: str,
    url: str,
    *,
    initial_state: dict[str, Any] | None = None,
    driver: Driver | None = None,
    verifier: Verifier | None = None,
    timeout_seconds: float = CAPTURE_TIMEOUT_SECONDS,
) -> None:
    """Open the sign-in window in a background thread, then check the result."""
    with _captures_lock:
        existing = _captures.get(session_id)
        if existing is not None and not existing.window_done.is_set():
            raise SessionError(
                "window_open",
                "A sign-in window is already open for this site. Finish or close it first.",
                http_status=409,
            )
        capture = _Capture(session_id=session_id)
        _captures[session_id] = capture
    run_driver = driver or default_window_driver
    deadline = time.monotonic() + timeout_seconds

    def publish(state: dict[str, Any]) -> None:
        capture.latest = state

    def run() -> None:
        try:
            try:
                opened = time.monotonic()
                capture.outcome = run_driver(url, initial_state, capture.stop, publish, deadline)
                logger.info(
                    "[Sessions] Sign-in window for %s closed (%s) after %.0fs",
                    session_id[:8], capture.outcome, time.monotonic() - opened,
                )
            except Exception as exc:  # noqa: BLE001 - reported to the user, not swallowed
                capture.error = type(exc).__name__
                logger.warning("[Sessions] Sign-in window failed: %s", type(exc).__name__)
            state = None
            try:
                state = _finish_window(store, capture)
            finally:
                capture.window_done.set()
            if state is not None:
                with _verifying_lock:
                    _verifying.add(session_id)
                try:
                    _verify_and_apply(store, session_id, url, state, verifier)
                finally:
                    with _verifying_lock:
                        _verifying.discard(session_id)
        finally:
            capture.window_done.set()
            capture.finished.set()

    capture.thread = threading.Thread(target=run, name=f"signin-{session_id[:8]}", daemon=True)
    store.update_browser_session(session_id, status=CAPTURING, message=None)
    capture.thread.start()


def finish_capture(
    store: MonitorStore,
    session_id: str,
    wait_seconds: float = FINISH_WAIT_SECONDS,
) -> dict[str, Any] | None:
    """The person pressed "I've signed in": close the window and start checking.

    Returns once the window is closed and the session is saved. The check
    that follows runs in the background, so the session is "verifying" here.
    """
    with _captures_lock:
        capture = _captures.get(session_id)
    if capture is None:
        return store.get_browser_session(session_id)
    capture.stop.set()
    capture.window_done.wait(wait_seconds)
    return store.get_browser_session(session_id)


def cancel_capture(session_id: str) -> None:
    with _captures_lock:
        capture = _captures.get(session_id)
    if capture is not None:
        capture.stop.set()
        capture.window_done.wait(FINISH_WAIT_SECONDS)


# ---- Use during checks ---------------------------------------------------------


def load_active_state(store: MonitorStore, session_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return (session, storage_state) for a usable saved sign-in."""
    session = store.get_browser_session(session_id)
    if session is None:
        raise SessionError("session_missing", "The saved sign-in for this monitor was removed.")
    if session["status"] != ACTIVE:
        raise SessionError(
            "session_expired",
            f"The saved sign-in \"{session['label']}\" needs you to sign in again.",
        )
    return session, decrypt_state(session["state_blob"])


def save_refreshed_state(
    store: MonitorStore,
    session: dict[str, Any],
    previous: dict[str, Any],
    refreshed: dict[str, Any] | None,
) -> None:
    """Keep rotated cookies so the sign-in stays alive between checks."""
    now = datetime.now(timezone.utc)
    if refreshed and not state_is_empty(refreshed) and (
        json.dumps(refreshed, sort_keys=True) != json.dumps(previous, sort_keys=True)
    ):
        store.update_browser_session(
            session["id"],
            state_blob=encrypt_state(refreshed),
            last_used_at=now,
        )
    else:
        store.update_browser_session(session["id"], last_used_at=now)


def mark_expired(store: MonitorStore, session: dict[str, Any], message: str) -> bool:
    """Mark a sign-in expired. Returns True only on the transition, so the
    caller raises one alert per expiry rather than one per check."""
    current = store.get_browser_session(session["id"])
    if current is None or current["status"] != ACTIVE:
        return False
    store.update_browser_session(
        session["id"],
        status=EXPIRED,
        message=message,
        expired_at=datetime.now(timezone.utc),
    )
    return True
