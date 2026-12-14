"""Generic public-site behavior: content selection, walls, JS shells, cadence."""

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.agent.human_loop import detect_human_loop_block
from app.config import get_settings
from app.models.schemas import DEFAULT_WEBSITE_GOAL
from app.scheduling import (
    LOCAL_CHECK_INTERVAL_SECONDS,
    PUBLIC_CHECK_INTERVAL_SECONDS,
    default_check_interval,
    is_due,
)
from app.services.monitoring import due_website_monitors
from app.storage.database import MonitorStore
from app.tools.page_extract import (
    detect_access_block,
    extract_content_links,
    extract_readable_text,
    looks_like_client_render,
)

LONG_PARAGRAPH = (
    "React lets you build user interfaces out of individual pieces called "
    "components. Create your own components and combine them into entire "
    "screens, pages, and apps. "
) * 6

DOCS_PAGE = f"""
<html><head><title>React</title></head><body>
  <nav>Learn Reference Community Blog</nav>
  <main>
    <h1>The library for web and native user interfaces</h1>
    <p>{LONG_PARAGRAPH}</p>
    <pre><code>function Video() {{ return &lt;div /&gt;; }}</code></pre>
    <p>Write components with code and markup. <a href="/learn">Learn React</a></p>
  </main>
  <footer>Copyright Meta</footer>
</body></html>
"""

LISTING_PAGE = """
<html><body>
  <article><h2>First story headline here</h2><p>First story summary text.</p></article>
  <article><h2>Second story headline here</h2><p>Second story summary text.</p></article>
  <article><h2>Third story headline here</h2><p>Third story summary text.</p></article>
</body></html>
"""


def test_code_sample_does_not_replace_a_docs_page() -> None:
    _, text = extract_readable_text(DOCS_PAGE)
    assert "The library for web and native user interfaces" in text
    assert "individual pieces called components" in text
    assert "function Video" in text
    assert "Learn Reference Community" not in text
    links = extract_content_links(DOCS_PAGE, "https://react.dev/")
    assert any(item.endswith("https://react.dev/learn") for item in links)


def test_short_paste_still_wins_over_long_site_chrome() -> None:
    # Pastebin keeps its chrome in plain <div>s, which are not dropped as
    # navigation. The paste is short, but it is the monitored document.
    chrome = " ".join(f"Public paste number {n} by someone 12 views" for n in range(30))
    html = f"""
    <html><body>
      <div class="top">Pastebin API tools faq paste Login Sign up SHARE TWEET</div>
      <div class="sidebar">{chrome}</div>
      <div class="source"><ol><li>candidate sanjana to report to placement cell</li></ol></div>
    </body></html>
    """
    _, text = extract_readable_text(html)
    assert text == "candidate sanjana to report to placement cell"


def test_listing_with_several_articles_keeps_every_article() -> None:
    _, text = extract_readable_text(LISTING_PAGE)
    assert "First story" in text
    assert "Second story" in text
    assert "Third story" in text


def test_footer_recaptcha_notice_on_a_normal_page_is_not_a_wall() -> None:
    html = f"""
    <html><body data-recaptcha-v3-integration="enabled">
      <main><p>{LONG_PARAGRAPH}</p></main>
      <form class="newsletter"><input name="email"><div class="g-recaptcha"></div></form>
      <p>This site is protected by reCAPTCHA and the Google Privacy Policy applies.</p>
    </body></html>
    """
    _, text = extract_readable_text(html)
    assert detect_access_block(html, text, status_code=200) is None
    # The same notice on a short page without a <main> landmark.
    short_html = (
        "<html><body><p>Admissions open. Deadline 30 September 2026.</p>"
        "<p>This site is protected by reCAPTCHA and the Google Privacy Policy "
        "and Terms of Service apply.</p></body></html>"
    )
    _, short_text = extract_readable_text(short_html)
    assert detect_access_block(short_html, short_text, status_code=200) is None


def test_short_bot_check_page_is_still_a_wall() -> None:
    html = """
    <html><body>
      <form action="/errors/validateCaptcha"><input type="hidden" name="amzn" value="x"></form>
      <p>Click the button below to continue shopping</p>
    </body></html>
    """
    _, text = extract_readable_text(html)
    blocked = detect_access_block(html, text, status_code=200)
    assert blocked is not None
    assert blocked.code == "captcha_required"


def test_challenge_markup_with_a_challenge_status_is_a_wall() -> None:
    html = f"<html><body><div id='cf-challenge'></div><p>{LONG_PARAGRAPH}</p></body></html>"
    _, text = extract_readable_text(html)
    blocked = detect_access_block(html, text, status_code=403)
    assert blocked is not None
    assert blocked.code == "captcha_required"


def test_sign_in_wall_is_reported_as_login_required() -> None:
    html = """
    <html><body>
      <h1>Happening now</h1>
      <button>Continue with Google</button><button>Continue with Apple</button>
      <label>Email or username</label><input name="user">
      <p>Already have an account? Sign in</p>
    </body></html>
    """
    _, text = extract_readable_text(html)
    blocked = detect_access_block(html, text, status_code=200)
    assert blocked is not None
    assert blocked.code == "login_required"


def test_password_field_on_a_short_page_is_a_login_wall() -> None:
    html = "<html><body><p>Sign in to continue</p><input type='password' name='p'></body></html>"
    _, text = extract_readable_text(html)
    blocked = detect_access_block(html, text, status_code=200)
    assert blocked is not None
    assert blocked.code == "login_required"


def test_long_page_with_sign_in_link_does_not_force_approval() -> None:
    text = f"Sign in Forgot password? {LONG_PARAGRAPH} Application deadline: 30 September 2026."
    assert detect_human_loop_block(page_text=text) is None


def test_noscript_fallback_page_asks_for_a_browser_render() -> None:
    html = "<html><body><p>You need to enable JavaScript to run this app.</p></body></html>"
    assert looks_like_client_render(html, "You need to enable JavaScript to run this app.")


def test_framework_shells_ask_for_a_browser_render() -> None:
    assert looks_like_client_render('<div id="app"></div>', "")
    assert looks_like_client_render('<div id="react-root"></div>', "Loading")
    assert not looks_like_client_render("<p>Short static page.</p>", "Short static page.")


def test_default_interval_is_short_only_for_local_hosts() -> None:
    assert default_check_interval("http://127.0.0.1:8765/") == LOCAL_CHECK_INTERVAL_SECONDS
    assert default_check_interval("http://localhost:3000/x") == LOCAL_CHECK_INTERVAL_SECONDS
    assert default_check_interval("http://192.168.1.20/") == LOCAL_CHECK_INTERVAL_SECONDS
    assert default_check_interval("https://www.bbc.com/news") == PUBLIC_CHECK_INTERVAL_SECONDS


def test_is_due_respects_the_interval() -> None:
    now = datetime(2026, 10, 29, 12, 0, tzinfo=timezone.utc)
    assert is_due(None, 300, now)
    assert not is_due(now - timedelta(seconds=60), 300, now)
    assert is_due(now - timedelta(seconds=300), 300, now)
    # Half a tick of slack keeps a 10-second monitor on a 10-second rhythm.
    assert is_due(now - timedelta(seconds=7), 10, now)


def test_scheduler_returns_only_due_website_monitors(tmp_path) -> None:
    store = MonitorStore(str(tmp_path / "due.db"))
    store.initialize()
    local = store.create_monitor("Local page.", "http://127.0.0.1:8765/")
    public = store.create_monitor("Public page.", "https://example.com/")
    daily = store.create_monitor("Daily page.", "https://example.org/", check_interval_seconds=86400)
    for monitor in (local, public, daily):
        store.mark_checked(monitor["id"])

    soon = datetime.now(timezone.utc) + timedelta(seconds=15)
    due = {item["id"] for item in due_website_monitors(store, soon)}
    assert due == {local["id"]}

    later = datetime.now(timezone.utc) + timedelta(seconds=PUBLIC_CHECK_INTERVAL_SECONDS + 5)
    due = {item["id"] for item in due_website_monitors(store, later)}
    assert due == {local["id"], public["id"]}

    stored = store.get_monitor(daily["id"])
    assert stored["check_interval_seconds"] == 86400
    assert stored["next_check_at"] is not None


def test_link_only_monitor_gets_a_default_goal_and_page_name(client: TestClient) -> None:
    response = client.post("/api/monitors", json={"url": "https://example.com/admissions/"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["goal"] == DEFAULT_WEBSITE_GOAL
    assert payload["name"] == "example.com/admissions"
    assert payload["check_interval_seconds"] == PUBLIC_CHECK_INTERVAL_SECONDS


def test_gmail_monitor_still_requires_a_goal(client: TestClient) -> None:
    response = client.post("/api/monitors", json={"kind": "gmail"})
    assert response.status_code == 422


def test_interval_can_be_set_and_changed(client: TestClient) -> None:
    created = client.post(
        "/api/monitors",
        json={"goal": "Watch it.", "url": "https://example.com/", "check_interval_seconds": 900},
    ).json()
    assert created["check_interval_seconds"] == 900
    updated = client.patch(
        f"/api/monitors/{created['id']}",
        json={"check_interval_seconds": 3600},
    )
    assert updated.status_code == 200
    assert updated.json()["check_interval_seconds"] == 3600
    assert updated.json()["enabled"] is True
    too_fast = client.post(
        "/api/monitors",
        json={"goal": "Watch it.", "url": "https://example.com/", "check_interval_seconds": 2},
    )
    assert too_fast.status_code == 422
    empty_patch = client.patch(f"/api/monitors/{created['id']}", json={})
    assert empty_patch.status_code == 422


def test_refused_client_is_a_blocked_check_not_an_auth_error() -> None:
    import httpx
    import pytest

    from app.tools.errors import WebpageToolError, is_blocking_error_code
    from app.tools.web_monitor import check_webpage

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="Forbidden")

    with pytest.raises(WebpageToolError) as exc:
        check_webpage(
            "https://example.com/refuses",
            client=httpx.Client(transport=httpx.MockTransport(handler)),
        )
    assert exc.value.code == "access_denied"
    assert is_blocking_error_code(exc.value.code)
    assert detect_human_loop_block(error_code="access_denied") is not None


def test_user_agent_is_honest_and_can_carry_a_contact(monkeypatch) -> None:
    from app.tools.http_identity import user_agent

    monkeypatch.setenv("CRAWLER_CONTACT", "")
    get_settings.cache_clear()
    plain = user_agent()
    monkeypatch.setenv("CRAWLER_CONTACT", "mailto:owner@example.com")
    get_settings.cache_clear()
    with_contact = user_agent()
    get_settings.cache_clear()
    assert plain == "Sentinel/0.2 (webpage-monitor)"
    assert with_contact == "Sentinel/0.2 (webpage-monitor; +mailto:owner@example.com)"
    assert "Mozilla" not in plain


def test_scheduler_endpoint_skips_a_monitor_that_is_not_due(client: TestClient) -> None:
    created = client.post(
        "/api/monitors",
        json={"goal": "Watch it.", "url": "https://example.com/"},
    ).json()
    store = client.app.state.store
    token = get_settings().scheduler_token
    headers = {"X-Sentinel-Scheduler": token}
    first = client.get("/api/internal/scheduler/monitors", headers=headers).json()["monitors"]
    assert [item["id"] for item in first] == [created["id"]]
    store.mark_checked(created["id"])
    second = client.get("/api/internal/scheduler/monitors", headers=headers).json()["monitors"]
    assert second == []
    status = client.get("/api/status").json()
    assert status["scheduler"] == "ok"
