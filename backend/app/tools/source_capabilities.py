"""Reusable source capabilities. None of these decide whether a goal is met."""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlparse
from xml.etree import ElementTree
import re

import httpx

from app.tools.errors import WebpageToolError
from app.tools.http_identity import source_headers
from app.tools.page_extract import extract_readable_text, normalize_readable_text

WEB_HTTP = "web_http"
WEB_BROWSER = "web_browser"
FEED = "feed"
CAPABILITIES = (FEED, WEB_HTTP, WEB_BROWSER)

_LINK = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_ALTERNATE = re.compile(
    r"""<link[^>]+rel=["']alternate["'][^>]*>""",
    re.IGNORECASE,
)
_HREF = re.compile(r"""href=["']([^"']+)["']""", re.IGNORECASE)
_TYPE = re.compile(r"""type=["']([^"']+)["']""", re.IGNORECASE)
_FEED_TYPES = ("rss", "atom", "xml")


@dataclass(frozen=True)
class CapabilityReport:
    """What this URL can support. The goal is not consulted."""

    url: str
    candidates: tuple[str, ...]
    notes: tuple[str, ...] = ()
    feed_url: str | None = None


@dataclass
class RetrievedSource:
    text: str
    retrieval_method: str
    final_url: str
    title: str | None = None
    notes: list[str] = field(default_factory=list)


def _path(url: str) -> str:
    return urlparse(url).path.lower().rstrip("/")


def _is_feed_path(url: str) -> bool:
    path = _path(url)
    return path.endswith((".xml", ".rss", ".atom")) or path.endswith(
        ("/feed", "/rss", "/atom", "/feeds/videos.xml")
    )


def _is_feed_document(body: str) -> bool:
    head = (body or "").lstrip()[:400].lower()
    return head.startswith("<?xml") or "<rss" in head or "<feed" in head


def _advertised_feed(body: str, page_url: str) -> str | None:
    for match in _ALTERNATE.finditer(body or ""):
        tag = match.group(0)
        kind = (_TYPE.search(tag).group(1) if _TYPE.search(tag) else "").lower()
        href_match = _HREF.search(tag)
        if href_match is None:
            continue
        if any(token in kind for token in _FEED_TYPES) or href_match.group(1).endswith(".xml"):
            href = href_match.group(1).strip()
            if href.startswith("//"):
                return "https:" + href
            if href.startswith("/"):
                parsed = urlparse(page_url)
                return f"{parsed.scheme}://{parsed.netloc}{href}"
            return href
    return None


def probe_source(url: str, fetch_text=None) -> CapabilityReport:
    """List retrieval methods this URL exposes.

    URL shape and response content select candidates. The user's goal does
    not, and no site is special-cased: a page that advertises an RSS or Atom
    feed in its HTML offers that feed, whatever site it is.
    """
    if _is_feed_path(url):
        return CapabilityReport(
            url,
            (FEED,),
            ("The URL is a feed address.",),
            feed_url=url,
        )
    body = ""
    if fetch_text is not None:
        try:
            body = fetch_text(url) or ""
        except Exception:
            body = ""
    if _is_feed_document(body):
        return CapabilityReport(url, (FEED,), ("The response is a feed document.",), feed_url=url)
    advertised = _advertised_feed(body, url)
    if advertised:
        return CapabilityReport(
            url,
            (FEED, WEB_HTTP),
            ("The page advertises a syndication feed.",),
            feed_url=advertised,
        )
    return CapabilityReport(
        url,
        (WEB_HTTP,),
        (
            "HTTP text is the retrieval method. Browser rendering is used only when that text is unusable.",
        ),
    )


def _child_text(node: ElementTree.Element, name: str) -> str:
    for child in list(node):
        if child.tag.rsplit("}", 1)[-1] == name:
            return " ".join((child.text or "").split())
    return ""


def _link_href(node: ElementTree.Element) -> str:
    """The entry's own page: RSS <link>text</link>, or the Atom link whose
    rel is "alternate" (the default when rel is absent)."""
    fallback = ""
    for child in list(node):
        if child.tag.rsplit("}", 1)[-1] != "link":
            continue
        href = (child.attrib.get("href") or "").strip()
        if href:
            rel = (child.attrib.get("rel") or "alternate").strip().lower()
            if rel == "alternate":
                return href
            fallback = fallback or href
            continue
        if child.text and child.text.strip():
            return child.text.strip()
    return fallback


def feed_entries(document: str) -> str:
    """Turn an RSS or Atom document into stable entry lines.

    Raises when the document is not a feed or lists no entries. It does not
    decide whether an entry matches a goal.
    """
    try:
        root = ElementTree.fromstring(document or "")
    except ElementTree.ParseError as exc:
        raise WebpageToolError("parse_failure", "The feed response was not valid XML.") from exc
    root_name = root.tag.rsplit("}", 1)[-1].lower()
    if root_name not in {"feed", "rss"}:
        raise WebpageToolError("unsupported_source", "This response is not an RSS or Atom feed.")
    entries: list[str] = []
    for node in root.iter():
        name = node.tag.rsplit("}", 1)[-1].lower()
        if name not in {"entry", "item"}:
            continue
        link = _link_href(node)
        # RSS <guid> or Atom <id>; an item with neither is identified by its link.
        entry_id = _child_text(node, "guid") or _child_text(node, "id") or link
        title = _child_text(node, "title")
        if not entry_id or not title:
            continue
        if not entry_id.lower().startswith(("http://", "https://")):
            # "tag:site,2024:post-1" or "yt:video:abc" -> the final segment.
            entry_id = entry_id.rsplit(":", 1)[-1]
        entry_id = "".join(entry_id.split())
        published = _child_text(node, "published") or _child_text(node, "updated") or _child_text(node, "pubDate")
        published = published.replace(" ", "T")
        summary = _child_text(node, "summary") or _child_text(node, "description")
        line = f"entry_id={entry_id}"
        if published:
            line += f" published={published.split()[0]}"
        line += f" title={title}"
        if link:
            line += f" | link={link}"
        if summary:
            line += f" | summary={summary[:500]}"
        entries.append(line)
    if not entries:
        raise WebpageToolError("empty_response", "The feed did not contain any entries.")
    return "\n".join(entries)


def read_feed(url: str, fetch_text, feed_url: str | None = None) -> RetrievedSource:
    target = feed_url or url
    document = fetch_text(target)
    if not document or not document.strip():
        raise WebpageToolError("empty_response", "The feed returned no content.")
    return RetrievedSource(
        text=feed_entries(document),
        retrieval_method=FEED,
        final_url=target,
        notes=["Used the advertised or given syndication feed."],
    )


def http_get_text(url: str, timeout: float = 15.0) -> str:
    try:
        response = httpx.get(
            url,
            timeout=timeout,
            follow_redirects=True,
            headers=source_headers(),
        )
    except httpx.TimeoutException as exc:
        raise WebpageToolError("timeout", "The source request timed out.") from exc
    except httpx.HTTPError as exc:
        raise WebpageToolError("connection_failure", "The source request failed.") from exc
    if response.status_code == 401:
        raise WebpageToolError(
            "authentication_required",
            "Authentication is required to read this source.",
            status_code=response.status_code,
        )
    if response.status_code == 403:
        raise WebpageToolError(
            "access_denied",
            "The source refused Sentinel (HTTP 403). Sentinel will not work around this.",
            status_code=response.status_code,
        )
    if response.status_code >= 400:
        raise WebpageToolError(
            "http_error",
            f"The source returned HTTP {response.status_code}.",
            status_code=response.status_code,
        )
    return response.text


def linked_evidence(text: str, fetch_text) -> str:
    """Fetch one linked document when a listing does not settle the goal.

    A PDF or failed fetch is reported as unavailable. It is not treated as
    proof that the item is irrelevant.
    """
    for match in _LINK.finditer(text or ""):
        link = match.group(0).rstrip(").,]")
        try:
            payload = fetch_text(link)
        except Exception as exc:
            raise WebpageToolError(
                "evidence_unavailable",
                f"A linked document could not be read: {link}",
            ) from exc
        if not payload or not str(payload).strip():
            raise WebpageToolError("evidence_unavailable", f"The linked document was empty: {link}")
        body = str(payload)
        if body.lstrip().startswith("%PDF") or "application/pdf" in body[:80].lower():
            raise WebpageToolError(
                "evidence_unavailable",
                f"The full text is a PDF and was not downloaded: {link}",
            )
        try:
            _title, readable = extract_readable_text(body, max_chars=2000)
        except Exception:
            readable = normalize_readable_text(body, max_chars=2000)
        if not readable:
            raise WebpageToolError(
                "evidence_unavailable",
                f"The linked document had no readable text: {link}",
            )
        return f"link={link}\n{readable[:2000]}"
    raise WebpageToolError(
        "evidence_unavailable",
        "The observation has no link that could provide more evidence.",
    )
