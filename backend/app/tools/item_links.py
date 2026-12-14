"""Links to the individual items a source lists (papers, videos, posts).

Nothing here decides whether an item matches the user's goal. The Analysis
Agent does that and names the items. This module only:

- turns a page's anchors or a feed's entries into a link catalog,
- finds which catalog entries belong to a piece of (possibly diffed) text,
- checks the agent's chosen links against that catalog so a link can never
  be invented.

All rules are generic HTML, RSS, and Atom handling. No site is named.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable

from app.models.schemas import ItemLink
from app.tools.content_diff import comparison_tokens
from app.tools.page_extract import normalize_source_url

MIN_LABEL_CHARS = 12
MIN_SHORT_LABEL_CHARS = 3
MAX_ITEM_LINKS = 10
_HAS_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)

_FEED_LINE = re.compile(
    r"^entry_id=\S+(?: published=\S*)? title=(?P<title>.*?)"
    r"(?: \| link=(?P<link>\S+))?(?: \| summary=.*)?$"
)


def parse_catalog(source_links: Iterable[str] | None) -> list[tuple[str, str]]:
    """Split "label | url" catalog lines into (label, url) pairs."""
    pairs: list[tuple[str, str]] = []
    for item in source_links or []:
        label, separator, url = str(item).rpartition("|")
        url = (url if separator else item).strip()
        label = label.strip() if separator else ""
        if url.lower().startswith(("http://", "https://")):
            pairs.append((label, url))
    return pairs


def feed_entry_links(text: str | None) -> list[str]:
    """Catalog lines for the entries of a feed observation."""
    found: list[str] = []
    seen: set[str] = set()
    for line in (text or "").splitlines():
        match = _FEED_LINE.match(line.strip())
        if not match or not match.group("link"):
            continue
        url = normalize_source_url(match.group("link")) or match.group("link")
        if url in seen:
            continue
        seen.add(url)
        title = " ".join(match.group("title").split())
        found.append(f"{title} | {url}" if title else url)
    return found


def _token_string(text: str | None) -> str:
    return " " + " ".join(comparison_tokens(text)) + " "


class TextIndex:
    """Match labels against text that may be raw or already word-diffed.

    Diffed assessment text is lowercased word tokens without punctuation,
    so a label is compared both as a raw substring and as a token sequence.
    """

    def __init__(self, text: str | None) -> None:
        self._raw = (text or "").casefold()
        self._tokens = _token_string(text)

    def contains(self, label: str, *, short_ok: bool = False) -> bool:
        """True when the label occurs in the text.

        Labels of 12+ characters match as a substring or token sequence.
        Shorter labels ("Test1321", "Vlog #4", "Q&A 2") match only when
        ``short_ok`` is set, and then only as whole words, so "Live" does
        not match inside "Delivery". Callers allow short labels only for
        items that are new since the previous observation, which keeps
        constant navigation labels such as "Home" or "Sign in" out.
        """
        cleaned = " ".join((label or "").split())
        if len(cleaned) >= MIN_LABEL_CHARS:
            if cleaned.casefold() in self._raw:
                return True
            tokens = comparison_tokens(cleaned)
            if len(tokens) < 2:
                return False
            return (" " + " ".join(tokens) + " ") in self._tokens
        if not short_ok or len(cleaned) < MIN_SHORT_LABEL_CHARS:
            return False
        if not _HAS_LETTER.search(cleaned):
            return False  # "1:01", "12", "4.5K": durations and counts
        tokens = comparison_tokens(cleaned)
        if tokens and (" " + " ".join(tokens) + " ") in self._tokens:
            return True
        pattern = r"(?<!\w)" + re.escape(cleaned.casefold()) + r"(?!\w)"
        return re.search(pattern, self._raw) is not None


def links_in_text(
    source_links: Iterable[str] | None,
    text: str | None,
    limit: int = 40,
    *,
    previous_text: str | None = None,
) -> list[str]:
    """Catalog lines whose label appears in the text.

    With ``previous_text``, a short label also counts when it is new: it
    occurs in the text now and did not occur before.
    """
    index = TextIndex(text)
    before = TextIndex(previous_text) if previous_text is not None else None
    matched: list[str] = []
    for item in source_links or []:
        label, separator, _url = str(item).rpartition("|")
        if not separator:
            continue
        found = index.contains(label) or (
            before is not None
            and index.contains(label, short_ok=True)
            and not before.contains(label, short_ok=True)
        )
        if found:
            matched.append(str(item))
            if len(matched) >= limit:
                break
    return matched


def _canonical(url: str) -> str:
    return normalize_source_url(url) or url.strip()


def newly_present_links(
    source_links: Iterable[str] | None,
    previous_text: str | None,
    current_text: str | None,
) -> list[tuple[str, str]]:
    """Catalog (label, url) pairs whose label is in the text now and was not before."""
    current = TextIndex(current_text)
    previous = TextIndex(previous_text)
    return [
        (label, url)
        for label, url in parse_catalog(source_links)
        if current.contains(label, short_ok=True) and not previous.contains(label, short_ok=True)
    ]


def ground_item_links(
    proposed: Iterable[ItemLink],
    source_links: Iterable[str] | None,
    *,
    previous_text: str | None = None,
    current_text: str | None = None,
    mention_text: str | None = None,
    meaningful: bool = True,
    allow: Callable[[str], bool] | None = None,
) -> list[ItemLink]:
    """Keep only links that exist in this observation's catalog.

    The agent's choices come first. A URL that is not in the catalog is
    dropped, so the alert never carries an invented link. When the agent
    judged the change meaningful but named no link, fall back to catalog
    items that are newly present in the text and that the agent itself
    mentioned in its changed items or summary.
    """
    if not meaningful:
        return []
    catalog = parse_catalog(source_links)
    by_url = {_canonical(url): (label, url) for label, url in catalog}
    grounded: list[ItemLink] = []
    seen: set[str] = set()
    for link in proposed or []:
        key = _canonical(link.url)
        if key not in by_url or key in seen:
            continue
        label, url = by_url[key]
        if allow is not None and not allow(url):
            continue
        seen.add(key)
        title = " ".join((link.title or "").split()) or label or url
        grounded.append(ItemLink(title=title[:200], url=url))
        if len(grounded) >= MAX_ITEM_LINKS:
            return grounded
    if grounded or not mention_text:
        return grounded
    current = TextIndex(current_text)
    previous = TextIndex(previous_text)
    mentioned = TextIndex(mention_text)
    for label, url in catalog:
        key = _canonical(url)
        if key in seen or (allow is not None and not allow(url)):
            continue
        if (
            current.contains(label, short_ok=True)
            and not previous.contains(label, short_ok=True)
            and mentioned.contains(label, short_ok=True)
        ):
            seen.add(key)
            grounded.append(ItemLink(title=label[:200], url=url))
            if len(grounded) >= MAX_ITEM_LINKS:
                break
    return grounded


def item_identity(url: str) -> str:
    """One key per item URL: case-insensitive host, sorted query, no fragment."""
    from urllib.parse import parse_qsl, urlencode, urlsplit

    parts = urlsplit(url.strip())
    query = urlencode(sorted(parse_qsl(parts.query, keep_blank_values=True)))
    path = parts.path.rstrip("/") or "/"
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}{path}?{query}"
