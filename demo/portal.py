"""A demo site behind a login, for rehearsing saved sign-ins.

    /portal/login        sign-in form (the demo account is shown on the page)
    /portal/notices      notices, visible only when signed in
    /portal/notices/<id> one notice
    /portal/post         publish one more notice
    /portal/logout-all   end every session, to rehearse "Sign-in required"
    /portal/reset        back to the original notices, everyone signed out

Sign-in sets an HttpOnly session cookie, like a real portal. Signed-out
visits to /portal/notices are redirected to /portal/login.
"""

from __future__ import annotations

import secrets
from html import escape
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, quote

DEMO_USERNAME = "student"
DEMO_PASSWORD = "demo-portal-2026"
COOKIE_NAME = "portal_session"

_NOTICES_INITIAL = [
    ("n101", "Library hours extended during exam week"),
    ("n102", "Hostel fee payment window is open"),
]
_NOTICES_TO_POST = [
    ("n201", "Mid-semester examination timetable published"),
    ("n202", "Placement drive: Software Engineer roles, register by Friday"),
    ("n203", "Revised lab schedule for 7th semester"),
]

STATE: dict = {"notices": list(_NOTICES_INITIAL), "posted": 0, "tokens": set()}

Response = tuple[int, str, str, dict[str, str]]
HTML = "text/html; charset=utf-8"
TEXT = "text/plain; charset=utf-8"


def _signed_in(cookie_header: str | None) -> bool:
    if not cookie_header:
        return False
    jar = SimpleCookie()
    try:
        jar.load(cookie_header)
    except Exception:
        return False
    morsel = jar.get(COOKIE_NAME)
    return morsel is not None and morsel.value in STATE["tokens"]


def _login_page(error: str = "", next_path: str = "/portal/notices") -> str:
    message = f'<p class="error">{escape(error)}</p>' if error else ""
    return f"""<!doctype html>
<html><head><title>Sign in - Demo Student Portal</title></head>
<body><main>
  <h1>Demo Student Portal</h1>
  <p>Sign in to continue.</p>{message}
  <form method="post" action="/portal/login">
    <input type="hidden" name="next" value="{escape(next_path)}">
    <label>Username <input name="username" autocomplete="username"></label>
    <label>Password <input type="password" name="password" autocomplete="current-password"></label>
    <button type="submit">Sign in</button>
  </form>
  <p>Demo account: {DEMO_USERNAME} / {DEMO_PASSWORD}</p>
</main></body></html>
"""


def _notices_page() -> str:
    items = "".join(
        f'<li><a href="/portal/notices/{notice_id}">{escape(title)}</a></li>'
        for notice_id, title in STATE["notices"]
    )
    return f"""<!doctype html>
<html><head><title>Notices - Demo Student Portal</title></head>
<body>
  <nav><a href="/portal/notices">Notices</a> <a href="/portal/logout">Sign out</a></nav>
  <main>
    <h1>Notice board</h1>
    <p>Welcome back, {DEMO_USERNAME}. Notices published by the college office:</p>
    <ul>{items}</ul>
  </main>
</body></html>
"""


def _redirect(location: str, extra: dict[str, str] | None = None) -> Response:
    headers = {"Location": location}
    headers.update(extra or {})
    return 302, f"Redirecting to {location}\n", TEXT, headers


def handle_get(path: str, query: str, cookie_header: str | None) -> Response | None:
    if not path.startswith("/portal"):
        return None
    if path == "/portal/login":
        next_path = parse_qs(query).get("next", ["/portal/notices"])[0]
        return 200, _login_page(next_path=next_path), HTML, {}
    if path == "/portal/post":
        if STATE["posted"] < len(_NOTICES_TO_POST):
            STATE["notices"].insert(0, _NOTICES_TO_POST[STATE["posted"]])
            STATE["posted"] += 1
            return 200, "notice posted\n", TEXT, {}
        return 200, "no more demo notices to post\n", TEXT, {}
    if path == "/portal/logout-all":
        STATE["tokens"].clear()
        return 200, "all sessions ended\n", TEXT, {}
    if path == "/portal/reset":
        STATE["notices"] = list(_NOTICES_INITIAL)
        STATE["posted"] = 0
        STATE["tokens"].clear()
        return 200, "portal reset\n", TEXT, {}
    if path == "/portal/logout":
        return _redirect("/portal/login", {"Set-Cookie": f"{COOKIE_NAME}=; Path=/portal; Max-Age=0"})
    if path == "/portal/public":
        # Opens for everyone, like a public site. Only signed-out visitors get
        # a Sign in button, so it shows whether a saved sign-in really works.
        prompt = "" if _signed_in(cookie_header) else '<a href="/portal/login">Sign in</a>'
        view = "your view" if _signed_in(cookie_header) else "the public view"
        body = (
            "<!doctype html><html><head><title>Public board - Demo Student Portal</title></head>"
            f"<body><nav>{prompt}</nav><main><h1>Public board</h1>"
            f"<p>This is {view} of the public board. Open day is on the first Monday of the month.</p>"
            "</main></body></html>"
        )
        return 200, body, HTML, {}
    if path == "/portal/open":
        # Identical for everyone, with no sign-in button at all.
        body = (
            "<!doctype html><html><head><title>Open notices - Demo Student Portal</title></head>"
            "<body><main><h1>Open notices</h1><p>These notices are shown to every visitor, "
            "signed in or not. The library opens at nine on weekdays.</p></main></body></html>"
        )
        return 200, body, HTML, {}
    if not _signed_in(cookie_header):
        return _redirect(f"/portal/login?next={quote(path)}")
    if path in ("/portal", "/portal/notices"):
        return 200, _notices_page(), HTML, {}
    if path.startswith("/portal/notices/"):
        notice_id = path.rsplit("/", 1)[-1]
        for item_id, title in STATE["notices"]:
            if item_id == notice_id:
                body = (
                    f"<!doctype html><html><head><title>{escape(title)}</title></head>"
                    f"<body><main><h1>{escape(title)}</h1><p>Posted by the college office.</p>"
                    "</main></body></html>"
                )
                return 200, body, HTML, {}
    return None


def handle_post(path: str, body: bytes) -> Response | None:
    if path != "/portal/login":
        return None
    form = parse_qs(body.decode("utf-8", errors="replace"))
    username = form.get("username", [""])[0]
    password = form.get("password", [""])[0]
    next_path = form.get("next", ["/portal/notices"])[0]
    if not next_path.startswith("/portal"):
        next_path = "/portal/notices"
    if username != DEMO_USERNAME or password != DEMO_PASSWORD:
        return 200, _login_page("Wrong username or password.", next_path), HTML, {}
    token = secrets.token_hex(16)
    STATE["tokens"].add(token)
    cookie = f"{COOKIE_NAME}={token}; Path=/portal; HttpOnly; SameSite=Lax"
    return _redirect(next_path, {"Set-Cookie": cookie})
