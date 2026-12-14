from __future__ import annotations

from dataclasses import dataclass, field
import difflib
import re

from app.tools.page_extract import hash_content, normalize_readable_text

_QUOTED = re.compile(r"[\"'“”‘’]([^\"'“”‘’]{2,80})[\"'“”‘’]")
_NAME_PHRASE = re.compile(
    r"\b(?:(?:my\s+name|name)\s+(?:which\s+is|is)|i\s+am)\s+"
    r"(?:(?:called|named)\s+)?[\"'“”‘’]?([A-Za-z][\w-]{1,40})",
    re.IGNORECASE,
)
_NAMED = re.compile(
    r"\b(?:name|named|called|keyword|value)\s+[\"'“”‘’]?([A-Za-z][\w-]{1,40})",
    re.IGNORECASE,
)
_CHANGES_TO = re.compile(
    r"\b(?:changes?\s+to|becomes?|shows?|contains?|mentions?)\s+"
    r"[\"'“”‘’]?([A-Za-z][\w-]{1,40})",
    re.IGNORECASE,
)
_ENTRY_LINE = re.compile(
    r"^entry_id=(\S+)(?: published=\S*)? title=(.*)$",
    re.MULTILINE,
)
_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "been",
        "being",
        "but",
        "by",
        "can",
        "could",
        "for",
        "from",
        "if",
        "in",
        "is",
        "it",
        "me",
        "moment",
        "my",
        "not",
        "of",
        "on",
        "or",
        "our",
        "out",
        "so",
        "that",
        "the",
        "this",
        "to",
        "was",
        "were",
        "when",
        "which",
        "will",
        "with",
        "would",
        "you",
        "your",
    }
)
_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|"
    r"dec(?:ember)?)"
)
_DATE = re.compile(
    rf"\b(?:\d{{1,2}}\s+{_MONTH}\.?\s+\d{{4}}|"
    rf"{_MONTH}\.?\s+\d{{1,2}},?\s+\d{{4}}|"
    rf"\d{{4}}-\d{{2}}-\d{{2}}|"
    rf"{_MONTH}\.?\s+\d{{1,2}})\b",
    re.IGNORECASE,
)
_COUNTER_WORDS = (
    r"likes?|views?|visitors?|comments?|submissions?|upvotes?|downloads?|"
    r"shares?|followers?|subscribers?|members?|stars?|forks?|watchers?|"
    r"watching|reactions?|replies|reviews?"
)
# "1,204 views", "8.73M subscribers", "1.2K likes": a tally next to a
# counter word. Tallies change constantly and never mean new content.
_COUNTER = re.compile(
    rf"\b\d[\d,.]*\s*[kKmMbB]?\s*(?:{_COUNTER_WORDS}|points?)\b",
    re.IGNORECASE,
)
_COUNTER_LABEL = re.compile(
    rf"\b(?:{_COUNTER_WORDS})\s*[:\-]?\s*\d[\d,.]*[kKmMbB]?\b",
    re.IGNORECASE,
)
_CURRENCY = re.compile(r"[$€£¥]\s?\d+(?:[.,]\d+)?")
_PERCENT = re.compile(r"\b\d+(?:[.,]\d+)?\s*%")
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_SIGNIFICANT_NUMBER = re.compile(
    r"\b(?:deadline|price|cost|version|score|due|chapter|page|issue)\s*[:#-]?\s*\d+(?:[.,]\d+)?",
    re.IGNORECASE,
)
_BARE_NUMBER = re.compile(r"\b\d+(?:[.,]\d+)?\s*[kKmM]?\b")
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9'-]*")

# Small pages are sent in full so the Analysis Agent still sees the
# observation. Larger pages are reduced to the material diff and split.
ASSESSMENT_BATCH_CHARS = 3500
FULL_TEXT_CHAR_BUDGET = ASSESSMENT_BATCH_CHARS

_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


@dataclass
class GoalMatch:
    targets: list[str] = field(default_factory=list)
    previous_contains: dict[str, bool] = field(default_factory=dict)
    current_contains: dict[str, bool] = field(default_factory=dict)
    previous_excerpt: str = ""
    current_excerpt: str = ""
    signal: str = "none"


def extract_goal_match(
    goal: str,
    previous: str | None,
    current: str | None,
) -> GoalMatch:
    """Deterministic goal-target presence comparison. Not website-specific."""
    old = previous or ""
    new = current or ""
    targets = _watched_terms(goal or "")
    match = GoalMatch(targets=targets)
    if not targets:
        match.previous_excerpt = normalize_readable_text(old)[:400]
        match.current_excerpt = normalize_readable_text(new)[:400]
        return match
    appeared = False
    disappeared = False
    moved = False
    excerpts_old: list[str] = []
    excerpts_new: list[str] = []
    for term in targets:
        in_old = _contains_term(old, term)
        in_new = _contains_term(new, term)
        match.previous_contains[term] = in_old
        match.current_contains[term] = in_new
        if in_old:
            excerpts_old.append(_term_window(old, term) or term)
        if in_new:
            excerpts_new.append(_term_window(new, term) or term)
        if in_new and not in_old:
            appeared = True
        if in_old and not in_new:
            disappeared = True
        if in_old and in_new and _term_window(old, term) != _term_window(new, term):
            moved = True
    match.previous_excerpt = " | ".join(excerpts_old) or normalize_readable_text(old)[:400]
    match.current_excerpt = " | ".join(excerpts_new) or normalize_readable_text(new)[:400]
    if appeared and disappeared:
        match.signal = "replaced"
    elif appeared:
        match.signal = "appeared"
    elif disappeared:
        match.signal = "disappeared"
    elif moved:
        match.signal = "moved"
    elif any(match.previous_contains.values()) or any(match.current_contains.values()):
        match.signal = "unchanged"
    return match


def observation_texts_equivalent(previous: str | None, current: str | None) -> bool:
    """True when snapshots match after dropping incidental presentation noise.

    Timestamps, labeled counters, and bare tallies do not count. Dates,
    years, prices, and other number-bearing phrases still count.
    """
    return material_signature(previous) == material_signature(current)


def summarize_text_change(previous: str | None, current: str | None, *, limit: int = 280) -> str:
    """Build a short text-level summary of how normalized content changed."""
    old = " ".join((previous or "").split())
    new = " ".join((current or "").split())
    if not old and new:
        return _clip(f"New content: {new}", limit)
    if old and not new:
        return "Monitored content was removed."
    if old == new:
        return "No meaningful content change."

    old_parts = [part for part in _SENTENCE.split(old) if part]
    new_parts = [part for part in _SENTENCE.split(new) if part]
    replaced: list[str] = []
    matcher = difflib.SequenceMatcher(a=old_parts, b=new_parts, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "replace":
            before = " ".join(old_parts[i1:i2]).strip()
            after = " ".join(new_parts[j1:j2]).strip()
            if before and after:
                replaced.append(f"{before} → {after}")
        elif tag == "delete":
            before = " ".join(old_parts[i1:i2]).strip()
            if before:
                replaced.append(f"Removed: {before}")
        elif tag == "insert":
            after = " ".join(new_parts[j1:j2]).strip()
            if after:
                replaced.append(f"Added: {after}")
        if len(replaced) >= 3:
            break
    if replaced:
        return _clip("; ".join(replaced), limit)
    return _clip(f"Content changed from '{old}' to '{new}'.", limit)


def _remember_term(found: list[str], seen: set[str], raw: str) -> None:
    term = raw.strip().strip("\"'“”‘’")
    key = term.lower()
    if len(term) < 2 or key in seen or key in _STOPWORDS:
        return
    seen.add(key)
    found.append(term)


def _watched_terms(goal: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for pattern in (_QUOTED, _NAME_PHRASE, _NAMED, _CHANGES_TO):
        for match in pattern.finditer(goal):
            _remember_term(found, seen, match.group(1))
    return found


def _contains_term(text: str, term: str) -> bool:
    if " " in term:
        return term.lower() in text.lower()
    return re.search(rf"\b{re.escape(term)}\b", text, re.IGNORECASE) is not None


def _term_window(text: str, term: str, radius: int = 90) -> str:
    match = re.search(re.escape(term), text, re.IGNORECASE)
    if match is None:
        return ""
    start = max(0, match.start() - radius)
    end = min(len(text), match.end() + radius)
    return normalize_readable_text(text[start:end])


def _without_counters(text: str) -> str:
    cleaned = _COUNTER.sub(" ", text or "")
    cleaned = _COUNTER_LABEL.sub(" ", cleaned)
    return normalize_readable_text(cleaned)


def _entry_map(text: str) -> dict[str, str]:
    return {
        match.group(1): match.group(2).strip()
        for match in _ENTRY_LINE.finditer(text or "")
    }


def _dates(text: str) -> set[str]:
    return {match.group(0).lower() for match in _DATE.finditer(text or "")}


def describe_observation_change(previous: str | None, current: str | None) -> str:
    """Report what differs between two observations.

    This does not read the user's goal and does not decide whether a goal
    is satisfied.
    """
    old = previous or ""
    new = current or ""
    if observation_texts_equivalent(old, new):
        return "The normalized observations are the same."

    lines: list[str] = []
    if _without_counters(old) == _without_counters(new):
        lines.append(
            "The only difference is counter-shaped text such as a like, view, or follower count."
        )

    old_entries = _entry_map(old)
    new_entries = _entry_map(new)
    if old_entries or new_entries:
        added = [item_id for item_id in new_entries if item_id not in old_entries]
        removed = [item_id for item_id in old_entries if item_id not in new_entries]
        retitled = [
            item_id
            for item_id in new_entries
            if item_id in old_entries and new_entries[item_id] != old_entries[item_id]
        ]
        if added:
            shown = ", ".join(
                f"{item_id} ({new_entries[item_id]})" for item_id in added
            )
            lines.append(f"Added item ids: {shown}")
        else:
            lines.append("Added item ids: none")
        if removed:
            lines.append("Removed item ids: " + ", ".join(removed))
        else:
            lines.append("Removed item ids: none")
        if retitled:
            shown = ", ".join(
                f"{item_id} ({old_entries[item_id]} -> {new_entries[item_id]})"
                for item_id in retitled
            )
            lines.append(f"Modified item titles: {shown}")
        else:
            lines.append("Modified item titles: none")

    old_dates = _dates(old)
    new_dates = _dates(new)
    if old_dates != new_dates:
        appeared = ", ".join(sorted(new_dates - old_dates)) or "none"
        disappeared = ", ".join(sorted(old_dates - new_dates)) or "none"
        lines.append(f"Date strings now present: {appeared}")
        lines.append(f"Date strings no longer present: {disappeared}")

    lines.append("Text diff: " + summarize_text_change(old, new))
    return "\n".join(lines)



def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


@dataclass(frozen=True)
class AssessmentPayload:
    """One bounded unit of previous/current text for the Analysis Agent."""

    unit_id: str
    previous_text: str
    current_text: str


def material_signature(text: str | None) -> str:
    """Stable comparison key with timestamps and incidental counters removed."""
    return " ".join(comparison_tokens(text))


def comparison_tokens(text: str | None) -> list[str]:
    """Tokens that can represent a real content change.

    Bare tallies are omitted. Dates, years, currency, percentages, and
    numbers tied to a generic quantity word are kept.
    """
    cleaned = _without_counters(text or "")
    if not cleaned:
        return []
    protected = _protected_spans(cleaned)
    tokens: list[str] = []
    cursor = 0
    for start, end, token in protected:
        tokens.extend(_bare_words(cleaned[cursor:start]))
        tokens.append(token)
        cursor = end
    tokens.extend(_bare_words(cleaned[cursor:]))
    return tokens


def assessment_payloads(
    previous: str | None,
    current: str | None,
) -> list[AssessmentPayload]:
    """Build the texts the Analysis Agent should see for one material change.

    A short pair is sent whole. A long pair is reduced to the changed
    spans and split so every span is still present in some payload.
    """
    if observation_texts_equivalent(previous, current):
        return []
    prev = previous or ""
    curr = current or ""
    if len(prev) + len(curr) <= FULL_TEXT_CHAR_BUDGET:
        return [
            AssessmentPayload(
                unit_id=_payload_id(prev, curr),
                previous_text=prev,
                current_text=curr,
            )
        ]
    spans = _change_spans(prev, curr)
    if not spans:
        spans = [(prev, curr)]
    return _pack_spans(spans)


def _payload_id(previous: str, current: str) -> str:
    return hash_content(
        material_signature(previous) + "\n---\n" + material_signature(current)
    )


def _protected_spans(text: str) -> list[tuple[int, int, str]]:
    found: list[tuple[int, int, str]] = []
    for pattern in (_DATE, _CURRENCY, _PERCENT, _YEAR, _SIGNIFICANT_NUMBER):
        for match in pattern.finditer(text):
            found.append(
                (match.start(), match.end(), " ".join(match.group(0).lower().split()))
            )
    found.sort()
    merged: list[tuple[int, int, str]] = []
    for start, end, token in found:
        if merged and start < merged[-1][1]:
            continue
        merged.append((start, end, token))
    return merged


def _bare_words(fragment: str) -> list[str]:
    stripped = _BARE_NUMBER.sub(" ", fragment or "")
    return [word.lower() for word in _WORD.findall(stripped)]


def _change_spans(previous: str, current: str) -> list[tuple[str, str]]:
    old_tokens = comparison_tokens(previous)
    new_tokens = comparison_tokens(current)
    matcher = difflib.SequenceMatcher(a=old_tokens, b=new_tokens, autojunk=False)
    spans: list[tuple[str, str]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        old_frag = " ".join(old_tokens[i1:i2]).strip()
        new_frag = " ".join(new_tokens[j1:j2]).strip()
        if old_frag or new_frag:
            spans.append((old_frag, new_frag))
    return spans


def _take_prefix(text: str, limit: int) -> tuple[str, str]:
    if len(text) <= limit:
        return text, ""
    cut = text.rfind(" ", 0, limit)
    if cut < max(1, limit // 2):
        cut = limit
    return text[:cut].strip(), text[cut:].strip()


def _split_pair(previous: str, current: str, limit: int) -> list[tuple[str, str]]:
    """Split a changed span so each piece's combined length stays in budget."""
    if not previous and not current:
        return []
    if len(previous) + len(current) <= limit:
        return [(previous, current)]
    pairs: list[tuple[str, str]] = []
    prev_rest = previous
    curr_rest = current
    while prev_rest or curr_rest:
        prev_budget = limit // 2 if curr_rest else limit
        taken_prev, prev_rest = _take_prefix(prev_rest, max(prev_budget, 1))
        curr_budget = max(1, limit - len(taken_prev))
        taken_curr, curr_rest = _take_prefix(curr_rest, curr_budget)
        if not taken_prev and not taken_curr:
            break
        pairs.append((taken_prev, taken_curr))
    return pairs


def _pack_spans(spans: list[tuple[str, str]]) -> list[AssessmentPayload]:
    batches: list[AssessmentPayload] = []
    prev_parts: list[str] = []
    curr_parts: list[str] = []
    size = 0

    def flush() -> None:
        nonlocal size
        if not prev_parts and not curr_parts:
            return
        previous = "\n".join(part for part in prev_parts if part)
        current = "\n".join(part for part in curr_parts if part)
        batches.append(
            AssessmentPayload(
                unit_id=_payload_id(previous, current),
                previous_text=previous,
                current_text=current,
            )
        )
        prev_parts.clear()
        curr_parts.clear()
        size = 0

    for old, new in spans:
        for prev_piece, curr_piece in _split_pair(old, new, ASSESSMENT_BATCH_CHARS):
            piece_size = len(prev_piece) + len(curr_piece)
            if size and size + piece_size > ASSESSMENT_BATCH_CHARS:
                flush()
            prev_parts.append(prev_piece)
            curr_parts.append(curr_piece)
            size += piece_size
    flush()
    return batches
