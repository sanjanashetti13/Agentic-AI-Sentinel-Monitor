"""Readable-text extraction and normalization for monitored pages."""

from __future__ import annotations

import hashlib
import re

from bs4 import BeautifulSoup

from app.tools.errors import WebpageToolError

_WHITESPACE = re.compile(r"\s+")
_RELATIVE_TIME = re.compile(
    r"\b(?:\d+\s+)?(?:seconds?|minutes?|hours?|days?|weeks?|months?|years?)\s+ago\b",
    re.IGNORECASE,
)
_LIVE_CLOCK = re.compile(
    r"\b(?:updated|as of|live)\s+\d{1,2}:\d{2}(?::\d{2})?\b",
    re.IGNORECASE,
)
_ISO_DATETIME = re.compile(
    r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?\b"
)
_SECONDS_CLOCK = re.compile(r"\b\d{1,2}:\d{2}:\d{2}\b")
_UUID = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.IGNORECASE,
)
_LONG_HEX = re.compile(r"\b[0-9a-f]{32,}\b", re.IGNORECASE)
_TRACKING_QUERY = re.compile(
    r"[?&](?:utm_[^=\s&]+|fbclid|gclid)=[^\s&]+",
    re.IGNORECASE,
)
_DROP_QUERY = re.compile(r"^(?:utm_.+|fbclid|gclid)$", re.IGNORECASE)
_AUTH_PATH = re.compile(
    r"/(?:login|log-in|signin|sign-in|signup|sign-up|register|logout|log-out|auth|oauth|join)(?:/|$)"
    r"|/[^/]*(?:login|log-in|signin|sign-in|signup|sign-up|logout|log-out|oauth)[^/]*(?:/|$)",
    re.IGNORECASE,
)
_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)
# Hosts that exist only to sign people in, named by their own first label
# ("accounts.", "login.", "sso."), not by any particular company.
_AUTH_HOST_PREFIXES = ("accounts.", "login.", "signin.", "sso.", "auth.")


def is_sign_in_url(url: str) -> bool:
    """True for a URL whose host or path is a sign-in page."""
    from urllib.parse import urlparse

    parsed = urlparse(url or "")
    host = (parsed.hostname or "").lower()
    if host.startswith(_AUTH_HOST_PREFIXES):
        return True
    return _AUTH_PATH.search(parsed.path or "") is not None


def label_quality(label: str) -> tuple[int, int]:
    """Rank link labels: more letters first, then longer.

    A listing often links one item several times: an empty thumbnail, a
    duration such as "10:43", a count, a "View" button, and the title. The
    title has the most letters, so it describes the item best.
    """
    text = label or ""
    return (len(_LETTER.findall(text)), len(text))

_STRONG_ERROR_MARKERS = (
    "not found (#404)",
    "this page is no longer available",
)

# A paste or raw-source page keeps its document in one of these nodes.
# A <pre> block is used only when it holds a large share of the page text,
# so a code sample on a docs page or blog does not replace the page. A
# non-empty <textarea> or .source node is the document itself (Pastebin and
# similar), however short it is next to the site chrome.
SOURCE_SELECTORS = (
    "pre",
    "textarea",
    ".source",
)
SHARE_LIMITED_SOURCE_SELECTORS = frozenset({"pre"})
# Landmarks that hold the main content on ordinary pages.
MAIN_SELECTORS = (
    "main",
    "[role='main']",
    "[itemprop='articleBody']",
    "article",
)
BODY_SELECTORS = SOURCE_SELECTORS + MAIN_SELECTORS
SOURCE_SHARE = 0.4
MAIN_SHARE = 0.3
_DROP_TAGS = ("script", "style", "nav", "header", "footer", "aside", "noscript")

# Visible text a bot or human-verification wall shows.
_CHALLENGE_PHRASES = (
    "verify you are human",
    "verify that you are human",
    "are you a robot",
    "not a robot",
    "complete the captcha",
    "solve the captcha",
    "enter the characters you see",
    "type the characters you see",
    "checking your browser",
    "checking if the site connection is secure",
    "unusual traffic from your computer",
    "press and hold",
    "press & hold",
    "access denied",
    "attention required",
    "please enable cookies",
)
_CHALLENGE_MARKUP = re.compile(
    r"captcha|cf-challenge|challenge-platform|cf-turnstile|px-captcha|"
    r"perimeterx|datadome|validatecaptcha|distil_r_captcha",
    re.IGNORECASE,
)
_LOGIN_PHRASES = (
    "sign in",
    "log in",
    "login",
    "sign up",
    "already have an account",
    "continue with google",
    "continue with apple",
    "continue with phone",
    "email or username",
    "email or phone",
    "forgot password",
    "password",
)
_NO_JS_PHRASES = (
    "enable javascript",
    "javascript is disabled",
    "javascript is required",
    "javascript must be enabled",
    "requires javascript",
    "turn on javascript",
    "you need to enable javascript",
    "scripts did not run",
    "please enable js",
)
# A challenge or sign-in wall is short. Longer pages that merely mention
# these words (a footer reCAPTCHA notice, a "Sign in" link) are content.
WALL_TEXT_CHARS = 1500
LOGIN_WALL_TEXT_CHARS = 800
# Challenge markup with no visible challenge wording counts only on a page
# that is otherwise nearly empty, which is what a bot interstitial looks like.
MARKUP_WALL_TEXT_CHARS = 400
_BENIGN_CAPTCHA_NOTICE = re.compile(
    r"(?:this (?:site|page|form) is )?protected by recaptcha"
    r"(?: and the google privacy policy and terms of service apply)?",
    re.IGNORECASE,
)


def normalize_whitespace(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip()


def hash_content(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalize_readable_text(text: str, max_chars: int = 24000) -> str:
    """Collapse whitespace and drop obvious ticking noise without removing dates."""
    cleaned = normalize_whitespace(text)
    cleaned = _RELATIVE_TIME.sub(" ", cleaned)
    cleaned = _LIVE_CLOCK.sub(" ", cleaned)
    cleaned = _ISO_DATETIME.sub(" ", cleaned)
    cleaned = _SECONDS_CLOCK.sub(" ", cleaned)
    cleaned = _UUID.sub(" ", cleaned)
    cleaned = _LONG_HEX.sub(" ", cleaned)
    cleaned = _TRACKING_QUERY.sub(" ", cleaned)
    cleaned = normalize_whitespace(cleaned)
    if max_chars > 0 and len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars]
    return cleaned


def _text_length(node) -> int:
    return len(normalize_whitespace(node.get_text(" ", strip=True)))


def content_root(soup):
    """Pick the node that holds the page's main content.

    Page chrome must already be removed. A paste/source node wins only when
    it holds most of the text. A landmark wins when it holds a fair share.
    A listing with several <article> elements keeps the whole body.
    """
    body = soup.body or soup
    total = _text_length(body)
    if total == 0:
        return body
    for selector in SOURCE_SELECTORS:
        found = soup.select_one(selector)
        if found is None:
            continue
        length = _text_length(found)
        if length == 0:
            continue
        if selector in SHARE_LIMITED_SOURCE_SELECTORS and length < total * SOURCE_SHARE:
            continue
        return found
    for selector in MAIN_SELECTORS:
        matches = soup.select(selector)
        if len(matches) != 1:
            continue
        if _text_length(matches[0]) >= total * MAIN_SHARE:
            return matches[0]
    return body


def extract_readable_text(html: str, max_chars: int = 24000) -> tuple[str | None, str]:
    try:
        soup = BeautifulSoup(html or "", "html.parser")
    except Exception as exc:
        raise WebpageToolError(
            "parse_failure",
            "Could not read the webpage content.",
        ) from exc
    title_tag = soup.find("title")
    title = title_tag.get_text(" ", strip=True) if title_tag else None
    for tag in soup.find_all(_DROP_TAGS):
        tag.decompose()
    source = content_root(soup)
    text = normalize_readable_text(source.get_text(" ", strip=True), max_chars=max_chars)
    return title, text


def mentions_no_javascript(text: str) -> bool:
    lowered = (text or "").lower()
    return any(phrase in lowered for phrase in _NO_JS_PHRASES)


def looks_like_client_render(html: str, text: str, min_chars: int = 80) -> bool:
    """True when the HTTP response is a script shell that a browser must render."""
    length = len(text or "")
    lowered = (html or "").lower()
    if length < min_chars:
        shell = (
            'id="root"' in lowered
            or "id='root'" in lowered
            or 'id="app"' in lowered
            or 'id="react-root"' in lowered
            or "__next" in lowered
            or "__nuxt" in lowered
            or "ng-version" in lowered
            or "data-reactroot" in lowered
        )
        if shell:
            return True
    # A "please enable JavaScript" page with little else on it.
    if length < WALL_TEXT_CHARS and mentions_no_javascript(text):
        return True
    # Large markup, almost no text: the content is drawn by scripts.
    if lowered and length < 400 and len(lowered) > 20000 and length / len(lowered) < 0.005:
        return True
    return False


def looks_like_error_page(text: str, title: str | None) -> bool:
    blob = f"{title or ''} {text or ''}".lower()
    return any(marker in blob for marker in _STRONG_ERROR_MARKERS)


def _markup_outside_scripts(html: str) -> str:
    """Drop script and style so site config cannot look like a challenge."""
    try:
        soup = BeautifulSoup(html or "", "html.parser")
    except Exception:
        return html or ""
    for tag in soup.find_all(("script", "style")):
        tag.decompose()
    return str(soup)


def _anchor_label(anchor) -> str:
    """Use the accessible name of a link when its visible text is empty."""
    label = normalize_whitespace(anchor.get_text(" ", strip=True))
    if not label:
        for attr in ("aria-label", "title"):
            label = normalize_whitespace(str(anchor.get(attr) or ""))
            if label:
                break
    if not label:
        node = anchor
        for _ in range(6):
            node = getattr(node, "parent", None)
            if node is None:
                break
            for heading in node.find_all(["h1", "h2", "h3", "h4"]):
                if anchor not in heading.descendants and heading not in anchor.descendants:
                    continue
                label = normalize_whitespace(heading.get_text(" ", strip=True))
                if label:
                    break
            if label:
                break
    return label[:120]


# Page sections are the page's own h1/h2 headings. Item titles are usually
# h3 or lower, so they do not split a section.
_SECTION_TAGS = frozenset({"h1", "h2"})
MAX_SECTION_TITLE_CHARS = 50
MAX_SECTION_TITLE_WORDS = 6
# A heading counts as a "shelf" only when it holds at least this many links,
# and sections are reported only when the page has at least two shelves.
MIN_LINKS_PER_SHELF = 3


def _is_section_title(title: str) -> bool:
    return (
        len(title) <= MAX_SECTION_TITLE_CHARS
        and len(title.split()) <= MAX_SECTION_TITLE_WORDS
    )


def extract_links_and_sections(
    html: str,
    page_url: str | None = None,
    *,
    limit: int = 120,
) -> tuple[list[str], dict[str, list[str]]]:
    """Return stable content links and the section each one appears under.

    Navigation chrome and tracking queries are omitted. The readable page
    text stays unchanged, so none of this affects the content hash or creates
    an assessment unit by itself.

    The second value maps a link's URL to the heading(s) of the section it
    sits in. It is empty unless the page has two or more sections that each
    hold several links (a page of shelves: uploads, clips, recommendations).
    A single list, such as a blog index, needs no section labels.
    """
    try:
        soup = BeautifulSoup(html or "", "html.parser")
    except Exception:
        return [], {}
    for tag in soup.find_all(_DROP_TAGS):
        tag.decompose()
    source = content_root(soup)
    from urllib.parse import urlparse

    best: dict[str, str] = {}
    where: dict[str, list[str]] = {}
    current = ""
    for node in source.descendants:
        name = getattr(node, "name", None)
        if name in _SECTION_TAGS:
            title = normalize_whitespace(node.get_text(" ", strip=True))
            if len(title) >= 2:
                # A section title is a short label ("Videos", "Most read").
                # A long heading is a headline: it ends the previous section
                # without starting one of its own.
                current = title if _is_section_title(title) else ""
            continue
        if name != "a" or not node.get("href"):
            continue
        normalized = normalize_source_url(str(node.get("href") or ""), page_url)
        if normalized is None or _AUTH_PATH.search(urlparse(normalized).path):
            continue
        label = _anchor_label(node)
        previous = best.get(normalized)
        if previous is None or label_quality(label) > label_quality(previous):
            best[normalized] = label
        if current:
            titles = where.setdefault(normalized, [])
            if current not in titles:
                titles.append(current)
    found_links = [
        f"{label} | {url}" if label else url
        for url, label in best.items()
    ]
    found_links.sort()
    if len(found_links) > limit:
        labeled = [item for item in found_links if " | " in item]
        labeled.sort(key=lambda item: len(item.split(" | ", 1)[0]), reverse=True)
        found_links = sorted(labeled[:limit] or found_links[:limit])
    return found_links, _shelf_sections(found_links, best, where)


def _shelf_sections(
    found_links: list[str],
    labels: dict[str, str],
    where: dict[str, list[str]],
) -> dict[str, list[str]]:
    kept = {item.rpartition("|")[2].strip() if "|" in item else item.strip() for item in found_links}
    candidates: dict[str, list[str]] = {}
    counts: dict[str, int] = {}
    for url in kept:
        label = (labels.get(url) or "").casefold()
        # A heading that is the link's own text (a title linking to itself)
        # is not a section the link belongs to.
        titles = [title for title in where.get(url, []) if title.casefold() != label]
        if not titles:
            continue
        candidates[url] = titles
        for title in titles:
            counts[title] = counts.get(title, 0) + 1
    shelves = {title for title, count in counts.items() if count >= MIN_LINKS_PER_SHELF}
    if len(shelves) < 2:
        return {}
    sections: dict[str, list[str]] = {}
    for url, titles in candidates.items():
        chosen = [title for title in titles if title in shelves]
        if chosen:
            sections[url] = chosen
    return sections


def extract_content_links(html: str, page_url: str | None = None, *, limit: int = 120) -> list[str]:
    """Return stable content links. Navigation chrome and tracking queries are omitted."""
    return extract_links_and_sections(html, page_url, limit=limit)[0]


def normalize_source_url(url: str, page_url: str | None = None) -> str | None:
    """Canonicalize an http(s) link so tracking parameters and order do not matter."""
    from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

    raw = (url or "").strip()
    if not raw or raw.lower().startswith(("mailto:", "javascript:", "tel:", "#")):
        return None
    if page_url and not raw.lower().startswith(("http://", "https://")):
        raw = urljoin(page_url, raw)
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return None
    query = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=False)
        if not _DROP_QUERY.match(key)
    ]
    query.sort()
    path = parsed.path.rstrip("/") or "/"
    return urlunparse(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            path,
            "",
            urlencode(query),
            "",
        )
    )


def _has_password_field(markup: str) -> bool:
    return re.search(r"<input[^>]+type=[\"']?password", markup or "", re.IGNORECASE) is not None


def challenge_in_text(text: str) -> bool:
    """Visible human-verification wording, or a short page that names a CAPTCHA."""
    lowered = _BENIGN_CAPTCHA_NOTICE.sub(" ", (text or "").lower())
    if any(phrase in lowered for phrase in _CHALLENGE_PHRASES):
        return len(lowered) < WALL_TEXT_CHARS
    return "captcha" in lowered and len(lowered) < WALL_TEXT_CHARS


def login_wall_in_text(text: str, *, password_field: bool = False) -> bool:
    """A short page whose text is mostly a sign-in prompt."""
    lowered = (text or "").lower()
    if not lowered or len(lowered) >= LOGIN_WALL_TEXT_CHARS:
        return False
    hits = sum(1 for phrase in _LOGIN_PHRASES if phrase in lowered)
    if password_field:
        return hits >= 1
    return hits >= 3


def otp_in_text(text: str) -> bool:
    lowered = (text or "").lower()
    if len(lowered) >= WALL_TEXT_CHARS:
        return False
    return (
        "one-time password" in lowered
        or "verification code" in lowered
        or re.search(r"\b(?:enter|send|resend)\s+(?:the\s+)?(?:otp|code)\b", lowered) is not None
        or re.search(r"\botp\b", lowered) is not None
    )


def paywall_in_text(text: str) -> bool:
    lowered = (text or "").lower()
    phrases = (
        "subscribe to continue",
        "subscribe to keep reading",
        "subscribe to read",
        "to continue reading, subscribe",
        "this article is for subscribers",
        "you've reached your free article limit",
        "you have reached your article limit",
    )
    return any(phrase in lowered for phrase in phrases)


def detect_access_block(
    html: str,
    text: str,
    status_code: int | None = None,
) -> WebpageToolError | None:
    """Recognize a page that stands between Sentinel and the content.

    A word such as "captcha" in an attribute, a footer, or a script config of
    an otherwise normal page is not a wall. A wall is short, or comes with a
    challenge status code, or says so in its visible text.
    """
    markup = _BENIGN_CAPTCHA_NOTICE.sub(" ", _markup_outside_scripts(html))
    readable = text or ""
    challenge_status = status_code in {401, 403, 429, 503}
    challenge_markup = _CHALLENGE_MARKUP.search(markup) is not None
    nearly_empty = len(readable) < MARKUP_WALL_TEXT_CHARS
    if (
        challenge_in_text(readable)
        or (challenge_markup and (nearly_empty or challenge_status))
    ):
        return WebpageToolError(
            "captcha_required",
            "A CAPTCHA or bot check is present. Sentinel will not solve it.",
            status_code=status_code,
        )
    if otp_in_text(readable):
        return WebpageToolError(
            "otp_required",
            "An OTP is required. Sentinel will not enter it.",
            status_code=status_code,
        )
    if login_wall_in_text(readable, password_field=_has_password_field(markup)):
        return WebpageToolError(
            "login_required",
            "This page shows a sign-in wall instead of content. Sentinel will not sign in.",
            status_code=status_code,
        )
    if paywall_in_text(readable):
        return WebpageToolError(
            "paywall",
            "This page is behind a paywall. Sentinel will not bypass it.",
            status_code=status_code,
        )
    return None
