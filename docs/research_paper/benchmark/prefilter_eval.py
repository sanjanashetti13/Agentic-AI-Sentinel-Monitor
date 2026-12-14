"""Controlled benchmark of Sentinel's change pre-filter.

Runs the project's own functions on hand-written page snapshots. Each pair is
labelled in advance as NOISE (should not reach the LLM) or MATERIAL (should).
Compares a plain SHA-256 of normalised text with Sentinel's material signature.
"""
import json
import time

from app.tools.content_diff import observation_texts_equivalent
from app.tools.page_extract import hash_content, normalize_readable_text, normalize_whitespace

BASES = {
    "video_channel": (
        "Sanjana @channel 1,204 subscribers 12 videos\n"
        "Lab demo walkthrough 3,410 views 2 days ago\n"
        "Agent design notes 980 views 1 week ago\n"
        "Intro to n8n scheduling 2,115 views 3 weeks ago"
    ),
    "paper_list": (
        "Daily Papers 14 Nov 2026\n"
        "Scaling tool use in small models 87 upvotes 12 comments\n"
        "Grounded web agents with verifiers 64 upvotes 5 comments\n"
        "Efficient retrieval for long context 41 upvotes 2 comments"
    ),
    "exam_notice": (
        "Notices updated 5 minutes ago\n"
        "Lab ESA timetable for 7th semester: 12 Dec 2026 to 16 Dec 2026\n"
        "Theory ISA results published\n"
        "Fee payment portal open"
    ),
    "product_page": (
        "Mechanical keyboard K8 Price $79.99 In stock\n"
        "4.6 out of 5 1,832 reviews\n"
        "Ships in 2 days. 312 people bought this in the past month"
    ),
    "forum_thread": (
        "Release planning thread 48 replies 1.2K views\n"
        "Latest: version 2.1 ships on Dec 5, 2026\n"
        "Posted 3 hours ago by maintainer"
    ),
    "job_board": (
        "Open roles 3 positions\n"
        "ML Engineer Bengaluru deadline 20 Dec 2026\n"
        "Backend Developer Hubballi deadline 18 Dec 2026\n"
        "Updated 10 minutes ago"
    ),
    "status_page": (
        "Service status: all systems operational\n"
        "Last refreshed 2026-11-14T09:12:44Z session 3f2a9c1e-77b0-4c1d-9e2f-0a6b5d4c3e21\n"
        "Server time 09:12:44"
    ),
}

# (base, label, kind, old -> new replacements or appended text)
CASES = [
    # NOISE: counters, relative times, layout
    ("video_channel", "NOISE", "view counts", [("3,410 views", "3,522 views"), ("980 views", "1,004 views")]),
    ("video_channel", "NOISE", "subscriber count", [("1,204 subscribers", "1,206 subscribers")]),
    ("video_channel", "NOISE", "relative time", [("2 days ago", "3 days ago")]),
    ("paper_list", "NOISE", "upvote counts", [("87 upvotes", "93 upvotes"), ("12 comments", "15 comments")]),
    ("paper_list", "NOISE", "whitespace/layout", [("\n", "\n\n   ")]),
    ("exam_notice", "NOISE", "updated-ago stamp", [("5 minutes ago", "8 minutes ago")]),
    ("product_page", "NOISE", "review count", [("1,832 reviews", "1,840 reviews")]),
    ("product_page", "NOISE", "bought-this tally", [("312 people", "318 people")]),
    ("forum_thread", "NOISE", "reply/view counts", [("48 replies", "51 replies"), ("1.2K views", "1.3K views")]),
    ("forum_thread", "NOISE", "relative time", [("3 hours ago", "4 hours ago")]),
    ("job_board", "NOISE", "updated-ago stamp", [("10 minutes ago", "25 minutes ago")]),
    ("job_board", "NOISE", "counts + time combined", [("10 minutes ago", "1 hour ago")]),
    ("status_page", "NOISE", "ISO timestamp", [("2026-11-14T09:12:44Z", "2026-11-14T09:13:54Z")]),
    ("status_page", "NOISE", "session id", [("3f2a9c1e-77b0-4c1d-9e2f-0a6b5d4c3e21", "8c1d0e2f-1a2b-4c3d-8e9f-112233445566")]),
    ("status_page", "NOISE", "live clock", [("Server time 09:12:44", "Server time 09:13:54")]),
    ("status_page", "MATERIAL", "outage reported", [("all systems operational", "partial outage in email delivery")]),
    # MATERIAL: new/removed items, dates, prices, versions, status words
    ("video_channel", "MATERIAL", "new video", [("Lab demo walkthrough", "Sentinel Review Test 0 views 1 minute ago\nLab demo walkthrough")]),
    ("video_channel", "MATERIAL", "video removed", [("\nAgent design notes 980 views 1 week ago", "")]),
    ("paper_list", "MATERIAL", "new paper", [("Daily Papers 14 Nov 2026\n", "Daily Papers 14 Nov 2026\nMulti-agent monitoring with hash gates 3 upvotes 0 comments\n")]),
    ("paper_list", "MATERIAL", "date rollover", [("14 Nov 2026", "15 Nov 2026")]),
    ("exam_notice", "MATERIAL", "exam rescheduled", [("12 Dec 2026", "15 Dec 2026")]),
    ("exam_notice", "MATERIAL", "new notice", [("Fee payment portal open", "Fee payment portal open\nLab ESA batch list released")]),
    ("product_page", "MATERIAL", "price change", [("$79.99", "$64.99")]),
    ("product_page", "MATERIAL", "stock status", [("In stock", "Out of stock")]),
    ("forum_thread", "MATERIAL", "version change", [("version 2.1", "version 2.2")]),
    ("forum_thread", "MATERIAL", "release date moved", [("Dec 5, 2026", "Dec 9, 2026")]),
    ("job_board", "MATERIAL", "deadline extended", [("deadline 20 Dec 2026", "deadline 27 Dec 2026")]),
    ("job_board", "MATERIAL", "position count", [("3 positions", "2 positions")]),
]


def apply(text, edits):
    for old, new in edits:
        assert old in text, (old, text)
        text = text.replace(old, new)
    return text


rows = []
t0 = time.perf_counter()
for base, label, kind, edits in CASES:
    before = BASES[base]
    after = apply(before, edits)
    naive_changed = hash_content(normalize_whitespace(before)) != hash_content(normalize_whitespace(after))
    raw_changed = hash_content(normalize_readable_text(before)) != hash_content(normalize_readable_text(after))
    sentinel_changed = not observation_texts_equivalent(before, after)
    rows.append({"base": base, "label": label, "kind": kind, "naive_changed": naive_changed,
                 "raw_hash_changed": raw_changed, "sentinel_changed": sentinel_changed})
elapsed = (time.perf_counter() - t0) / len(CASES) * 1000

noise = [r for r in rows if r["label"] == "NOISE"]
material = [r for r in rows if r["label"] == "MATERIAL"]
summary = {
    "pairs": len(rows),
    "noise_pairs": len(noise),
    "material_pairs": len(material),
    "naive_noise_passed_to_llm": sum(r["naive_changed"] for r in noise),
    "naive_material_detected": sum(r["naive_changed"] for r in material),
    "raw_noise_passed_to_llm": sum(r["raw_hash_changed"] for r in noise),
    "sentinel_noise_passed_to_llm": sum(r["sentinel_changed"] for r in noise),
    "raw_material_detected": sum(r["raw_hash_changed"] for r in material),
    "sentinel_material_detected": sum(r["sentinel_changed"] for r in material),
    "ms_per_pair": round(elapsed, 3),
}
for r in rows:
    print(f'{r["label"]:8} {r["kind"]:24} naive={int(r["naive_changed"])} raw={int(r["raw_hash_changed"])} sentinel={int(r["sentinel_changed"])}')
print(json.dumps(summary, indent=1))
