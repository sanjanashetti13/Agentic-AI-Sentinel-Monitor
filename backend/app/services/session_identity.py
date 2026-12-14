"""Which account is a saved sign-in signed in as?

Read from what the signed-in page itself says: an account label that carries
an email, "Signed in as …", "Welcome back, …". Nothing is guessed: if the
page does not say, the answer is None and the UI says so.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
# Addresses a site prints about itself (contact, support), not the user's.
_ROLE_ADDRESSES = frozenset(
    {
        "noreply", "no-reply", "donotreply", "support", "info", "contact", "help",
        "admin", "sales", "hello", "team", "privacy", "legal", "press", "careers",
        "service", "webmaster", "abuse", "billing", "feedback", "office", "enquiry",
        "inquiry", "jobs", "media", "security", "mail", "email", "customerservice",
    }
)
_ACCOUNT_HINT = re.compile(
    r"account|profile|user|signed in|logged in|log out|logout|sign out|my\s", re.IGNORECASE
)
_ATTRIBUTE = re.compile(
    r'(?:aria-label|title|alt|data-email|data-user|data-username|data-account)\s*=\s*"([^"]{3,200})"',
    re.IGNORECASE,
)
_SCRIPTS = re.compile(r"<(script|style)\b.*?</\1\s*>", re.IGNORECASE | re.DOTALL)
# One token (a name, a username, an email; dots only between word characters,
# so a sentence-ending full stop is not part of it), then at most one more
# word separated by a single space.
_WHO = r"[A-Za-z0-9][\w@'\-]*(?:\.[\w@'\-]+)*(?:\s[A-Za-z][\w'\-]+)?"
# Phrases that name the person. "Hello" and "Hi" need a comma or colon so
# "Hello world" and "Hi there" do not count.
_STRONG_PHRASE = re.compile(
    r"(?:signed\s+in\s+as|logged[\s\-]+in\s+as|you\s+are\s+logged\s+in\s+as)\s*[:,]?\s+"
    rf"(?P<who>{_WHO})",
    re.IGNORECASE,
)
_GREETING = re.compile(
    r"\b(?:welcome\s+back|welcome|hello|hi)\s*[,:]\s*"
    rf"(?P<who>{_WHO})",
    re.IGNORECASE,
)
_NOT_A_NAME = frozenset(
    {
        "there", "everyone", "guest", "visitor", "friend", "again", "world", "back",
        "to", "our", "the", "user", "you", "all", "sign", "log", "login", "signin",
        "and", "welcome", "home", "new", "member", "members",
    }
)
# A second word is part of a name only if it looks like one.
_NOT_A_SURNAME = frozenset(
    {
        "sign", "log", "logout", "signout", "settings", "your", "not", "you",
        "account", "profile", "menu", "orders", "dashboard", "my", "notices",
    }
)


def _real_email(value: str) -> str | None:
    for match in _EMAIL.finditer(value):
        email = match.group(0).strip(".")
        local = email.split("@", 1)[0].lower()
        if local not in _ROLE_ADDRESSES:
            return email
    return None


def _clean_name(raw: str) -> str | None:
    words = [word.strip(".,:;!?") for word in raw.split()]
    words = [word for word in words if word]
    if not words or words[0].lower() in _NOT_A_NAME:
        return None
    keep = words[:1]
    if (
        len(words) > 1
        and "@" not in words[0]
        and words[0][0].isupper()
        and words[1][0].isupper()
        and words[1].lower() not in _NOT_A_SURNAME
    ):
        keep = words[:2]
    name = " ".join(keep)
    if len(name) < 2 or name.isdigit():
        return None
    return name[:60]


def _candidates(html: str, text: str) -> Iterable[tuple[int, str]]:
    stripped = _SCRIPTS.sub(" ", html or "")
    for match in _ATTRIBUTE.finditer(stripped):
        value = " ".join(match.group(1).split())
        if not _ACCOUNT_HINT.search(value):
            continue
        email = _real_email(value)
        if email:
            yield 3, email
        for phrase in (_STRONG_PHRASE, _GREETING):
            found = phrase.search(value)
            if found:
                name = _clean_name(found.group("who"))
                if name:
                    yield 3, name
    for phrase, score in ((_STRONG_PHRASE, 3), (_GREETING, 2)):
        found = phrase.search(text or "")
        if found:
            who = found.group("who")
            candidate = _real_email(who) or _clean_name(who)
            if candidate:
                yield score, candidate
    email = _real_email(text or "")
    if email:
        yield 1, email


MIN_ACCOUNT_SCORE = 2


def extract_account(html: str | None, text: str | None) -> str | None:
    """The account a signed-in page says it is, or None when it does not say.

    Only labelled evidence counts: an account label, "Signed in as", or a
    greeting. An address that merely appears in the page text could be
    anyone's, so it is never presented as the signed-in account.
    """
    best: tuple[int, str] | None = None
    for score, value in _candidates(html or "", text or ""):
        if score >= MIN_ACCOUNT_SCORE and (best is None or score > best[0]):
            best = (score, value)
    return best[1] if best else None
