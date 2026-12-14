"""Saved sign-ins: the person signs in, Sentinel reuses the session.

No real browser or network is used: the sign-in window and the page
renderer are stand-ins.
"""

import json
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.models.schemas import ActionDecision, MeaningfulChangeAssessment
from app.services import browser_sessions as sessions
from app.services.monitoring import due_website_monitors, run_monitor_check
from app.storage.database import MonitorStore
from app.tools.errors import WebpageToolError
from app.tools.web_monitor import render_webpage

PORTAL = "https://portal.example.edu"
NOTICES = f"{PORTAL}/notices"
COOKIE = {
    "name": "portal_session",
    "value": "token-1",
    "domain": "portal.example.edu",
    "path": "/",
    "expires": -1,
    "httpOnly": True,
    "secure": True,
    "sameSite": "Lax",
}


def _notices_html(*titles: str) -> str:
    items = "".join(f'<li><a href="/notices/{i}">{t}</a></li>' for i, t in enumerate(titles))
    return f"<html><body><main><h1>Notice board</h1><ul>{items}</ul></main></body></html>"


LOGIN_HTML = (
    "<html><body><h1>Sign in</h1><form><input name='u'>"
    "<input type='password' name='p'><button>Sign in</button></form></body></html>"
)


class FakeSite:
    """A signed-in-only site. Cookies rotate on every visit, like real ones."""

    def __init__(self) -> None:
        self.valid = {"token-1"}
        self.titles = ["Library hours extended during exam week"]
        self.seen_states: list[dict] = []
        self.visits = 0

    def render(self, url, timeout, *, storage_state=None, on_state=None):
        self.visits += 1
        self.seen_states.append(storage_state)
        token = next(
            (c["value"] for c in (storage_state or {}).get("cookies", []) if c["name"] == "portal_session"),
            None,
        )
        if token not in self.valid:
            return 200, LOGIN_HTML, f"{PORTAL}/login?next=/notices"
        rotated = f"token-{self.visits + 1}"
        self.valid.add(rotated)
        if on_state is not None:
            on_state({"cookies": [dict(COOKIE, value=rotated)], "origins": []})
        return 200, _notices_html(*self.titles), url


def _store(tmp_path) -> MonitorStore:
    store = MonitorStore(str(tmp_path / "sessions.db"))
    store.initialize()
    return store


def _active_session(store: MonitorStore, user_id: str = "user-1") -> dict:
    return store.create_browser_session(
        user_id=user_id,
        label="College portal",
        site_origin=PORTAL,
        start_url=NOTICES,
        status=sessions.ACTIVE,
        state_blob=sessions.encrypt_state({"cookies": [COOKIE], "origins": []}),
    )


def _alert(goal, analysis):
    return ActionDecision(
        action_type="create_alert",
        human_loop_state="notification",
        summary=analysis.summary,
        reason=analysis.reason,
        user_notification=analysis.summary,
        requires_approval=False,
    )


def _new_notice(goal, previous, current):
    return MeaningfulChangeAssessment(
        meaningful_change=True,
        summary="A new notice was published.",
        reason="New notice.",
        action_required=True,
        changed_items=["Mid-semester examination timetable published"],
    )


# ---- Storage and parsing ------------------------------------------------------


def test_state_is_encrypted_at_rest(tmp_path) -> None:
    store = _store(tmp_path)
    session = _active_session(store)
    raw = store.get_browser_session(session["id"])["state_blob"]
    assert "token-1" not in raw
    assert sessions.decrypt_state(raw)["cookies"][0]["value"] == "token-1"
    view = sessions.public_session(store, store.get_browser_session(session["id"]))
    assert view["cookie_count"] == 1
    assert "state_blob" not in view and "token-1" not in json.dumps(view, default=str)


def test_netscape_cookie_file_is_imported() -> None:
    text = (
        "# Netscape HTTP Cookie File\n"
        "portal.example.edu\tFALSE\t/\tTRUE\t1893456000\tportal_session\tabc\n"
        "#HttpOnly_.example.edu\tTRUE\t/\tFALSE\t0\tprefs\tdark\n"
    )
    state = sessions.parse_cookie_file(text, NOTICES)
    first, second = state["cookies"]
    assert first["name"] == "portal_session" and first["secure"] is True and first["expires"] == 1893456000
    assert second["httpOnly"] is True and second["expires"] == -1


def test_extension_json_and_storage_state_are_imported() -> None:
    exported = json.dumps(
        [
            {"name": "sid", "value": "1", "domain": ".example.edu", "path": "/",
             "expirationDate": 1893456000.5, "secure": True, "httpOnly": True,
             "sameSite": "no_restriction"},
            {"name": "lang", "value": "en", "domain": "portal.example.edu",
             "session": True, "sameSite": "unspecified"},
        ]
    )
    state = sessions.parse_cookie_file(exported, NOTICES)
    assert state["cookies"][0]["sameSite"] == "None"
    assert state["cookies"][1]["expires"] == -1 and state["cookies"][1]["sameSite"] == "Lax"
    playwright_state = json.dumps({"cookies": [COOKIE], "origins": [{"origin": PORTAL, "localStorage": []}]})
    assert sessions.parse_cookie_file(playwright_state, NOTICES)["origins"][0]["origin"] == PORTAL
    with pytest.raises(sessions.SessionError):
        sessions.parse_cookie_file("not a cookie file", NOTICES)


# ---- Rendering with a session ---------------------------------------------------


def test_render_passes_the_session_and_returns_refreshed_cookies() -> None:
    site = FakeSite()
    refreshed = {}
    observation = render_webpage(
        NOTICES,
        render_page=site.render,
        storage_state={"cookies": [COOKIE], "origins": []},
        on_state=lambda state: refreshed.update(state),
    )
    assert "Library hours" in observation.text
    assert site.seen_states[0]["cookies"][0]["value"] == "token-1"
    assert refreshed["cookies"][0]["value"] == "token-2"


def test_redirect_to_sign_in_page_is_reported_as_login_required() -> None:
    site = FakeSite()
    site.valid.clear()
    with pytest.raises(WebpageToolError) as exc:
        render_webpage(NOTICES, render_page=site.render, storage_state={"cookies": [COOKIE], "origins": []})
    assert exc.value.code == "login_required"


# ---- Sign-in window -------------------------------------------------------------


def _verifier(
    ok: bool = True,
    account: str | None = "student@example.edu",
    message: str | None = None,
    confirmed: bool | None = True,
):
    def verify(state, url):
        return sessions.VerifyResult(
            ok,
            confirmed=confirmed if ok else None,
            account=account if ok else None,
            page_title="Notices - College portal" if ok else None,
            message=None if ok else (message or "Sentinel was sent back to the sign-in page."),
            code=None if ok else "login_required",
        )

    return verify


def _settled(store, session_id, timeout=5):
    """Wait for the background sign-in check to finish."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        session = store.get_browser_session(session_id)
        if session["status"] not in (sessions.CAPTURING, sessions.VERIFYING):
            return session
        time.sleep(0.02)
    raise AssertionError("the sign-in check did not finish")


def _fake_driver(states: list[dict], outcome: str = "done"):
    def driver(url, initial_state, stop, publish, deadline):
        for state in states:
            publish(state)
        if outcome != "done":
            return outcome
        while not stop.is_set() and time.monotonic() < deadline:
            stop.wait(0.01)
        return "done" if stop.is_set() else "timeout"

    return driver


def test_window_capture_keeps_the_cookies_on_done(tmp_path) -> None:
    store = _store(tmp_path)
    session = store.create_browser_session(
        user_id="u", label="Portal", site_origin=PORTAL, start_url=NOTICES, status=sessions.CAPTURING
    )
    sessions.start_capture(
        store, session["id"], NOTICES,
        driver=_fake_driver([{"cookies": [COOKIE], "origins": []}]),
        verifier=_verifier(),
    )
    assert sessions.is_capturing(session["id"])
    closed = sessions.finish_capture(store, session["id"])
    assert closed["status"] in (sessions.VERIFYING, sessions.ACTIVE)  # saved, then checked
    done = _settled(store, session["id"])
    assert done["status"] == sessions.ACTIVE and done["account"] == "student@example.edu"
    assert done["page_title"] == "Notices - College portal" and done["verified_at"] is not None
    assert sessions.decrypt_state(done["state_blob"])["cookies"][0]["value"] == "token-1"


def test_closing_the_window_keeps_the_latest_cookies(tmp_path) -> None:
    store = _store(tmp_path)
    session = store.create_browser_session(
        user_id="u", label="Portal", site_origin=PORTAL, start_url=NOTICES, status=sessions.CAPTURING
    )
    sessions.start_capture(
        store, session["id"], NOTICES,
        driver=_fake_driver([{"cookies": [COOKIE], "origins": []}], outcome="closed"),
        verifier=_verifier(),
    )
    sessions.finish_capture(store, session["id"])
    assert _settled(store, session["id"])["status"] == sessions.ACTIVE


def test_a_sign_in_that_does_not_work_is_never_called_signed_in(tmp_path) -> None:
    store = _store(tmp_path)
    session = store.create_browser_session(
        user_id="u", label="Portal", site_origin=PORTAL, start_url=NOTICES, status=sessions.CAPTURING
    )
    sessions.start_capture(
        store, session["id"], NOTICES,
        driver=_fake_driver([{"cookies": [COOKIE], "origins": []}]),
        verifier=_verifier(ok=False),
    )
    sessions.finish_capture(store, session["id"])
    failed = _settled(store, session["id"])
    assert failed["status"] == sessions.EXPIRED and failed["account"] is None
    assert "sign-in page" in failed["message"]
    # The cookies are kept so "Check sign-in" can try again without a new login.
    assert sessions.decrypt_state(failed["state_blob"])["cookies"]
    # An unexpected failure in the check is reported, not swallowed.
    def boom(state, url):
        raise RuntimeError("renderer crashed")

    again = store.create_browser_session(
        user_id="u", label="Portal", site_origin=PORTAL, start_url=NOTICES, status=sessions.ACTIVE,
        state_blob=sessions.encrypt_state({"cookies": [COOKIE], "origins": []}),
    )
    sessions.start_verification(store, again["id"], verifier=boom)
    broken = _settled(store, again["id"])
    assert broken["status"] == sessions.EXPIRED and "RuntimeError" in broken["message"]


def test_check_sign_in_can_recover_an_expired_session(tmp_path) -> None:
    store = _store(tmp_path)
    session = _active_session(store)
    store.update_browser_session(session["id"], status=sessions.EXPIRED, message="old")
    sessions.start_verification(store, session["id"], verifier=_verifier(account="sanjana@example.com"))
    ok = _settled(store, session["id"])
    assert ok["status"] == sessions.ACTIVE and ok["account"] == "sanjana@example.com" and ok["message"] is None
    empty = store.create_browser_session(
        user_id="u", label="Empty", site_origin=PORTAL, start_url=NOTICES, status=sessions.EXPIRED
    )
    try:
        sessions.start_verification(store, empty["id"], verifier=_verifier())
    except sessions.SessionError as exc:
        assert exc.code == "no_cookies"
    else:
        raise AssertionError("an empty session has nothing to check")


def test_a_check_interrupted_by_a_restart_does_not_stay_in_progress(tmp_path) -> None:
    store = _store(tmp_path)
    for status in (sessions.CAPTURING, sessions.VERIFYING):
        store.create_browser_session(
            user_id="u", label=status, site_origin=PORTAL, start_url=NOTICES, status=status
        )
    kept = _active_session(store)
    restarted = MonitorStore(str(tmp_path / "sessions.db"))
    restarted.initialize()
    states = {item["label"]: item for item in restarted.list_browser_sessions("u")}
    assert states["capturing"]["status"] == sessions.EXPIRED and "restarted" in states["capturing"]["message"]
    assert states["verifying"]["status"] == sessions.EXPIRED
    assert restarted.get_browser_session(kept["id"])["status"] == sessions.ACTIVE


# ---- The check itself: what Sentinel sees with the saved sign-in ----------------------

ACCOUNT_HTML = (
    "<html><head><title>Notices - College portal</title></head><body>"
    '<button aria-label="Account: Sanjana (sanjana@example.edu)"></button>'
    "<main><h1>Notice board</h1><p>Library hours extended during exam week. "
    + "Notices are posted here by the college office every week. " * 3
    + "</p></main></body></html>"
)


def test_verification_reads_the_page_and_the_account() -> None:
    seen = {}

    def renderer(url, timeout, *, storage_state=None, on_state=None):
        seen["state"] = storage_state
        if on_state:
            on_state({"cookies": [dict(COOKIE, value="token-2")], "origins": []})
        return 200, ACCOUNT_HTML, url

    result = sessions.verify_session({"cookies": [COOKIE], "origins": []}, NOTICES, renderer=renderer)
    assert result.ok and result.account == "sanjana@example.edu"
    assert result.page_title == "Notices - College portal"
    assert seen["state"]["cookies"][0]["value"] == "token-1"
    assert result.state["cookies"][0]["value"] == "token-2"  # rotated cookies are kept


# ---- Is the person really signed in, or does the page open for anyone? ----------------

BOARD_TEXT = "Open day is on the first Monday of the month and the library opens at nine. " * 3
SIGNED_OUT_PAGE = (
    "<html><head><title>Public board</title></head><body><nav><a href='/login'>Sign in</a></nav>"
    f"<main><h1>Public board</h1><p>{BOARD_TEXT}</p></main></body></html>"
)
SIGNED_IN_PAGE = (
    "<html><head><title>Public board</title></head><body><nav><span>Menu</span></nav>"
    f"<main><h1>Public board</h1><p>{BOARD_TEXT}</p></main></body></html>"
)
NO_PROMPT_PAGE = (
    "<html><head><title>Open notices</title></head><body>"
    f"<main><h1>Open notices</h1><p>{BOARD_TEXT}</p></main></body></html>"
)
PUBLIC_URL = f"{PORTAL}/board"


def _renderer(signed_in_html: str, signed_out_html: str):
    def render(url, timeout, *, storage_state=None, on_state=None):
        return 200, (signed_in_html if storage_state is not None else signed_out_html), url

    return render


def _verify(signed_in_html: str, signed_out_html: str):
    return sessions.verify_session(
        {"cookies": [COOKIE], "origins": []}, PUBLIC_URL, renderer=_renderer(signed_in_html, signed_out_html)
    )


def test_cookies_that_change_nothing_are_reported_as_not_signed_in(tmp_path) -> None:
    # The page is public, so it opens either way. With the session it still
    # shows the Sign in button, exactly as it does without one.
    result = _verify(SIGNED_OUT_PAGE, SIGNED_OUT_PAGE)
    assert result.ok and result.confirmed is False
    store = _store(tmp_path)
    session = store.create_browser_session(
        user_id="u", label="Public", site_origin=PORTAL, start_url=PUBLIC_URL, status=sessions.VERIFYING,
        state_blob=sessions.encrypt_state({"cookies": [COOKIE], "origins": []}),
    )
    stored = sessions.apply_verification(store, session["id"], result)
    assert stored["status"] == sessions.EXPIRED and stored["confirmed"] is False
    assert "still shows a Sign in button" in stored["message"] and "Import cookies" in stored["message"]


def test_a_sign_in_button_that_disappears_confirms_the_sign_in(tmp_path) -> None:
    result = _verify(SIGNED_IN_PAGE, SIGNED_OUT_PAGE)
    assert result.ok and result.confirmed is True and result.account is None
    store = _store(tmp_path)
    session = store.create_browser_session(
        user_id="u", label="Public", site_origin=PORTAL, start_url=PUBLIC_URL, status=sessions.VERIFYING,
        state_blob=sessions.encrypt_state({"cookies": [COOKIE], "origins": []}),
    )
    stored = sessions.apply_verification(store, session["id"], result)
    assert stored["status"] == sessions.ACTIVE and stored["confirmed"] is True and stored["message"] is None


def test_a_page_that_looks_the_same_for_everyone_cannot_be_confirmed(tmp_path) -> None:
    result = _verify(NO_PROMPT_PAGE, NO_PROMPT_PAGE)
    assert result.ok and result.confirmed is None
    store = _store(tmp_path)
    session = store.create_browser_session(
        user_id="u", label="Open", site_origin=PORTAL, start_url=PUBLIC_URL, status=sessions.VERIFYING,
        state_blob=sessions.encrypt_state({"cookies": [COOKIE], "origins": []}),
    )
    stored = sessions.apply_verification(store, session["id"], result)
    # It still opens, so monitoring can use it, but it is not called "signed in".
    assert stored["status"] == sessions.ACTIVE and stored["confirmed"] is None
    assert "cannot confirm you are signed in" in stored["message"]


def test_a_page_that_needs_a_sign_in_which_the_session_passes_is_confirmed() -> None:
    result = _verify(NO_PROMPT_PAGE, LOGIN_HTML)  # signed out: a sign-in form
    assert result.ok and result.confirmed is True


def test_the_account_label_confirms_without_a_second_visit() -> None:
    visits: list[bool] = []

    def render(url, timeout, *, storage_state=None, on_state=None):
        visits.append(storage_state is not None)
        return 200, ACCOUNT_HTML, url

    result = sessions.verify_session({"cookies": [COOKIE], "origins": []}, NOTICES, renderer=render)
    assert result.confirmed is True and result.account == "sanjana@example.edu"
    assert visits == [True]


def test_verification_fails_on_a_sign_in_redirect_and_on_a_login_wall() -> None:
    def redirected(url, timeout, *, storage_state=None, on_state=None):
        return 200, LOGIN_HTML, f"{PORTAL}/login?next=/notices"

    failed = sessions.verify_session({"cookies": [COOKIE], "origins": []}, NOTICES, renderer=redirected)
    assert not failed.ok and failed.code == "login_required"
    assert "asked it to sign in again" in failed.message and "I've signed in" in failed.message

    def wall(url, timeout, *, storage_state=None, on_state=None):
        return 200, LOGIN_HTML, url  # no redirect, but the page is a sign-in form

    assert sessions.verify_session({"cookies": [COOKIE], "origins": []}, NOTICES, renderer=wall).code == "login_required"

    def refused(url, timeout, *, storage_state=None, on_state=None):
        return 403, "<html><body>Forbidden</body></html>", url

    denied = sessions.verify_session({"cookies": [COOKIE], "origins": []}, NOTICES, renderer=refused)
    assert denied.code == "access_denied" and "Import cookies" in denied.message


def test_window_timeout_and_empty_capture_need_a_new_sign_in(tmp_path) -> None:
    store = _store(tmp_path)
    timed = store.create_browser_session(
        user_id="u", label="Portal", site_origin=PORTAL, start_url=NOTICES, status=sessions.CAPTURING
    )
    sessions.start_capture(
        store, timed["id"], NOTICES, driver=_fake_driver([{"cookies": [COOKIE], "origins": []}]), timeout_seconds=0.05
    )
    deadline = time.monotonic() + 5
    while sessions.is_capturing(timed["id"]) and time.monotonic() < deadline:
        time.sleep(0.02)
    after = store.get_browser_session(timed["id"])
    assert after["status"] == sessions.EXPIRED and "timed out" in after["message"]

    empty = store.create_browser_session(
        user_id="u", label="Portal", site_origin=PORTAL, start_url=NOTICES, status=sessions.CAPTURING
    )
    sessions.start_capture(store, empty["id"], NOTICES, driver=_fake_driver([{"cookies": [], "origins": []}]))
    assert sessions.finish_capture(store, empty["id"])["status"] == sessions.EXPIRED


def test_window_prefers_installed_browser_and_falls_back(monkeypatch, tmp_path) -> None:
    from app.services import own_browser

    exe = tmp_path / "chrome.exe"
    exe.write_text("")
    monkeypatch.setattr(own_browser, "_CANDIDATES", {"chrome": (str(exe),), "edge": (str(tmp_path / "none.exe"),)})
    assert own_browser.find_browser("auto") == ("chrome", str(exe))
    assert own_browser.find_browser("edge") is None
    assert own_browser.find_browser("chromium") is None

    calls: list[str] = []

    def installed(executable, url, state, stop, publish, deadline):
        calls.append("installed")
        return "done"

    def bundled(url, state, stop, publish, deadline):
        calls.append("bundled")
        return "done"

    monkeypatch.setattr(own_browser, "own_browser_driver", installed)
    monkeypatch.setattr(sessions, "playwright_window_driver", bundled)
    args = (NOTICES, None, threading.Event(), lambda state: None, time.monotonic() + 5)
    assert sessions.default_window_driver(*args) == "done" and calls == ["installed"]

    def broken(*_a):
        raise RuntimeError("BrowserDidNotStart")

    monkeypatch.setattr(own_browser, "own_browser_driver", broken)
    assert sessions.default_window_driver(*args) == "done" and calls == ["installed", "bundled"]

    monkeypatch.setenv("SIGN_IN_BROWSER", "chromium")
    monkeypatch.setattr(own_browser, "own_browser_driver", installed)
    sessions.default_window_driver(*args)
    assert calls[-1] == "bundled"


# ---- API ------------------------------------------------------------------------------


def test_api_sign_in_flow_import_ownership_and_delete(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr(
        sessions, "default_window_driver", _fake_driver([{"cookies": [COOKIE], "origins": []}])
    )
    monkeypatch.setattr(sessions, "verify_session", _verifier())
    store = client.app.state.store
    started = client.post("/api/sessions/login", json={"url": NOTICES, "label": "College portal"})
    assert started.status_code == 200
    body = started.json()
    assert body["status"] == "capturing" and body["site_origin"] == PORTAL and body["account"] is None
    done = client.post(f"/api/sessions/{body['id']}/done").json()
    assert done["status"] in ("verifying", "active")
    _settled(store, body["id"])
    done = client.get("/api/sessions").json()["sessions"][0]
    assert done["status"] == "active" and done["cookie_count"] == 1
    assert done["account"] == "student@example.edu" and done["page_title"] == "Notices - College portal"
    listed = client.get("/api/sessions").json()
    assert [item["id"] for item in listed["sessions"]] == [body["id"]]
    assert "token-1" not in json.dumps(listed)

    imported = client.post(
        "/api/sessions/import",
        json={"url": NOTICES, "label": "", "content": json.dumps([COOKIE])},
    )
    assert imported.status_code == 200 and imported.json()["label"] == "portal.example.edu"
    assert imported.json()["status"] in ("verifying", "active")
    _settled(store, imported.json()["id"])
    client.delete(f"/api/sessions/{imported.json()['id']}")

    # Cookies that do not work are reported, and "Check sign-in" can run again.
    monkeypatch.setattr(sessions, "verify_session", _verifier(ok=False))
    bad = client.post("/api/sessions/import", json={"url": NOTICES, "label": "Bad", "content": json.dumps([COOKIE])}).json()
    _settled(store, bad["id"])
    shown = [item for item in client.get("/api/sessions").json()["sessions"] if item["id"] == bad["id"]][0]
    assert shown["status"] == "expired" and shown["account"] is None and "sign-in page" in shown["message"]
    monkeypatch.setattr(sessions, "verify_session", _verifier(account="sanjana@example.com"))
    assert client.post(f"/api/sessions/{bad['id']}/verify").status_code == 200
    _settled(store, bad["id"])
    assert [i for i in client.get("/api/sessions").json()["sessions"] if i["id"] == bad["id"]][0]["account"] == "sanjana@example.com"
    client.delete(f"/api/sessions/{bad['id']}")

    stranger = TestClient(client.app)
    assert stranger.get("/api/sessions").json()["sessions"] == []
    assert stranger.delete(f"/api/sessions/{body['id']}").status_code == 404
    other = stranger.post(
        "/api/monitors", json={"url": NOTICES, "goal": "x", "session_id": body["id"]}
    )
    assert other.status_code == 422

    monitor = client.post("/api/monitors", json={"url": NOTICES, "goal": "New notices", "session_id": body["id"]})
    assert monitor.status_code == 200
    assert monitor.json()["session_id"] == body["id"]
    assert monitor.json()["check_interval_seconds"] == 900
    assert client.delete(f"/api/sessions/{body['id']}").status_code == 409
    client.delete(f"/api/monitors/{monitor.json()['id']}")
    assert client.delete(f"/api/sessions/{body['id']}").status_code == 204


def test_window_can_be_turned_off_but_import_still_works(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("ENABLE_INTERACTIVE_LOGIN", "false")
    get_settings.cache_clear()
    try:
        refused = client.post("/api/sessions/login", json={"url": NOTICES})
        assert refused.status_code == 403
        assert client.get("/api/sessions").json()["interactive_login"] is False
        monkeypatch.setattr(sessions, "verify_session", _verifier())
        assert client.post(
            "/api/sessions/import", json={"url": NOTICES, "content": json.dumps([COOKIE])}
        ).status_code == 200
    finally:
        monkeypatch.delenv("ENABLE_INTERACTIVE_LOGIN")
        get_settings.cache_clear()


# ---- Monitoring with a session ---------------------------------------------------


def test_session_monitor_alerts_then_pauses_on_expiry_and_resumes(tmp_path, monkeypatch) -> None:
    store = _store(tmp_path)
    session = _active_session(store)
    monitor = store.create_monitor("Tell me about new notices", NOTICES, user_id="user-1", session_id=session["id"])
    site = FakeSite()
    monkeypatch.setattr("app.tools.web_monitor.render_page_with_playwright", site.render)

    def no_plain_http(*args, **kwargs):
        raise AssertionError("a signed-in page must not be read without its session")

    monkeypatch.setattr("app.services.monitoring.http_get_text", no_plain_http)
    monkeypatch.setattr("app.services.monitoring.fetch_monitor_page", no_plain_http)

    baseline = run_monitor_check(store, monitor["id"])
    assert baseline.change_status == "baseline"
    assert baseline.fetch_method == "browser"
    saved = sessions.decrypt_state(store.get_browser_session(session["id"])["state_blob"])
    assert saved["cookies"][0]["value"] == "token-2"  # rotated cookie kept

    site.titles.insert(0, "Mid-semester examination timetable published")
    changed = run_monitor_check(store, monitor["id"], assess_fn=_new_notice, action_fn=_alert)
    assert changed.alert_id
    assert [link.url for link in changed.new_item_links] == [f"{PORTAL}/notices/0"]

    site.valid.clear()  # the site ends every session
    expired = run_monitor_check(store, monitor["id"])
    assert expired.change_status == "blocked"
    assert store.get_browser_session(session["id"])["status"] == sessions.EXPIRED
    sign_in_alerts = [a for a in store.list_alerts() if a["summary"].startswith("Sign-in required")]
    assert len(sign_in_alerts) == 1
    assert sign_in_alerts[0]["human_loop_state"] == "blocked_requires_user"

    visits = site.visits
    again = run_monitor_check(store, monitor["id"])  # a manual "Check now"
    assert again.change_status == "blocked"
    assert site.visits == visits  # no visit with a known-dead session
    assert len([a for a in store.list_alerts() if a["summary"].startswith("Sign-in required")]) == 1
    later = datetime.now(timezone.utc) + timedelta(hours=1)
    assert monitor["id"] not in {m["id"] for m in due_website_monitors(store, later)}

    # The person signs in again: checks resume against the last good snapshot.
    site.valid.add("token-fresh")
    store.update_browser_session(
        session["id"],
        status=sessions.ACTIVE,
        state_blob=sessions.encrypt_state({"cookies": [dict(COOKIE, value="token-fresh")], "origins": []}),
        message=None,
    )
    assert monitor["id"] in {m["id"] for m in due_website_monitors(store, later)}
    resumed = run_monitor_check(store, monitor["id"])
    assert resumed.change_status == "unchanged"
