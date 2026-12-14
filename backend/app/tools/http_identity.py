"""How Sentinel identifies itself when it reads a public page.

Sentinel names itself honestly. It does not impersonate a browser to get
past bot detection: a site that refuses this client is reported as blocked
and the user decides what to do, the same as a CAPTCHA or sign-in wall.

Some sites (Wikimedia, for example) require automated clients to include a
contact address. Set CRAWLER_CONTACT in backend/.env to a URL or email you
control and it is appended to the User-Agent.
"""

from __future__ import annotations

from app.config import get_settings

PRODUCT = "Sentinel/0.2"
ACCEPT_LANGUAGE = "en-US,en;q=0.9"


def user_agent() -> str:
    contact = get_settings().crawler_contact.strip()
    if contact:
        return f"{PRODUCT} (webpage-monitor; +{contact})"
    return f"{PRODUCT} (webpage-monitor)"


USER_AGENT = f"{PRODUCT} (webpage-monitor)"


def page_headers() -> dict[str, str]:
    return {
        "User-Agent": user_agent(),
        "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.8",
        "Accept-Language": ACCEPT_LANGUAGE,
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }


def source_headers() -> dict[str, str]:
    return {
        "User-Agent": user_agent(),
        "Accept": "*/*",
        "Accept-Language": ACCEPT_LANGUAGE,
    }
