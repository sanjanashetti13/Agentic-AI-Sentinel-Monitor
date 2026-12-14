"""Page sections: telling a source's own uploads from clips, shorts and
recommendations shown on the same page.

Generic HTML only. The page shapes below mimic a channel home, a blog index
and a news front page; nothing here names a site.
"""

from app.agent.sentinel_agent import ANALYSIS_PROMPT, _clean_link_sections
from app.models.schemas import ActionDecision, MeaningfulChangeAssessment, SentinelResult
from app.services.monitoring import _analysis_text, run_monitor_check
from app.storage.database import MonitorStore
from app.tools.page_extract import extract_links_and_sections, hash_content

BASE = "https://video.example.org"

MIXED_PAGE = f"""
<html><body><main>
  <h1>Demo Channel</h1>
  <a href="/watch?v=featured1">Featured launch trailer</a>
  <a href="https://twitter.example.org/demo">Social</a>
  <section>
    <h2>Videos</h2>
    <h3><a href="/watch?v=v1">Building a game engine, part 3</a></h3>
    <h3><a href="/watch?v=v2">Why my code was slow</a></h3>
    <h3><a href="/watch?v=v3">Q and A stream highlights</a></h3>
  </section>
  <section>
    <h2>Top community clips</h2>
    <h3><a href="/clip/c1">Funniest moment ever</a></h3><p>Clipped by fan_one</p>
    <h3><a href="/clip/c2">He actually did it</a></h3><p>Clipped by fan_two</p>
    <h3><a href="/clip/c3">Chat went wild</a></h3><p>Clipped by fan_three</p>
  </section>
  <section>
    <h2>Shorts</h2>
    <h3><a href="/shorts/s1">Ten second trick</a></h3>
    <h3><a href="/shorts/s2">Cat on the keyboard</a></h3>
    <h3><a href="/shorts/s3">Speedrun split</a></h3>
  </section>
</main></body></html>
"""


def _sections(html: str) -> dict[str, list[str]]:
    return extract_links_and_sections(html, BASE)[1]


def test_each_shelf_link_is_reported_with_its_heading() -> None:
    links, sections = extract_links_and_sections(MIXED_PAGE, BASE)
    assert sections[f"{BASE}/watch?v=v1"] == ["Videos"]
    assert sections[f"{BASE}/clip/c2"] == ["Top community clips"]
    assert sections[f"{BASE}/shorts/s3"] == ["Shorts"]
    # A heading with fewer than three links (here the two under the page's
    # own h1) is not a shelf, so those links carry no section.
    assert f"{BASE}/watch?v=featured1" not in sections
    assert any(item.startswith("Funniest moment ever | ") for item in links)


def test_a_single_list_page_gets_no_section_labels() -> None:
    blog = """
    <html><body><main>
      <h1>Blog</h1>
      <h2><a href="/p/1">First post title here</a></h2><a href="/p/1#c">Comments</a>
      <h2><a href="/p/2">Second post title here</a></h2><a href="/p/2#c">Comments</a>
      <h2><a href="/p/3">Third post title here</a></h2><a href="/p/3#c">Comments</a>
    </main></body></html>
    """
    assert _sections(blog) == {}
    listing = (
        "<html><body><main><h1>Daily papers</h1>"
        + "".join(f'<article><h3><a href="/papers/{i}">Paper number {i}</a></h3></article>' for i in range(6))
        + "</main></body></html>"
    )
    assert _sections(listing) == {}


def test_a_long_headline_is_not_a_section_for_the_links_after_it() -> None:
    page = """
    <html><body><main>
      <h2>Most read</h2>
      <a href="/s/1">First most read story title</a><a href="/s/2">Second most read story title</a>
      <a href="/s/3">Third most read story title</a>
      <h2>Latest</h2>
      <a href="/s/4">Fourth latest story title</a><a href="/s/5">Fifth latest story title</a>
      <a href="/s/6">Sixth latest story title</a>
      <h2>Government announces a sweeping reform of the national exam system today</h2>
      <a href="/s/7">Related reading one here</a><a href="/s/8">Related reading two here</a>
      <a href="/s/9">Related reading three here</a>
    </main></body></html>
    """
    sections = _sections(page)
    assert sections[f"{BASE}/s/1"] == ["Most read"]
    assert sections[f"{BASE}/s/4"] == ["Latest"]
    # Links under a headline are neither "Latest" nor labelled by the headline.
    assert f"{BASE}/s/7" not in sections


def test_a_shelf_title_that_links_to_itself_is_not_the_links_own_section() -> None:
    page = """
    <html><body><main>
      <h2><a href="/tab/videos">Videos</a></h2>
      <a href="/watch?v=a1">Alpha upload title</a><a href="/watch?v=a2">Beta upload title</a>
      <a href="/watch?v=a3">Gamma upload title</a>
      <h2>Clips</h2>
      <a href="/clip/b1">Delta clip title</a><a href="/clip/b2">Epsilon clip title</a>
      <a href="/clip/b3">Zeta clip title</a>
    </main></body></html>
    """
    sections = _sections(page)
    assert f"{BASE}/tab/videos" not in sections
    assert sections[f"{BASE}/watch?v=a2"] == ["Videos"]


def test_a_link_shown_in_two_shelves_lists_both() -> None:
    page = """
    <html><body><main>
      <h2>Featured</h2>
      <a href="/watch?v=x">Shared upload title</a><a href="/watch?v=f1">Featured two title</a>
      <a href="/watch?v=f2">Featured three title</a>
      <h2>Videos</h2>
      <a href="/watch?v=x">Shared upload title</a><a href="/watch?v=v1">Video two title</a>
      <a href="/watch?v=v2">Video three title</a>
    </main></body></html>
    """
    assert _sections(page)[f"{BASE}/watch?v=x"] == ["Featured", "Videos"]


# ---- What the Analysis Agent is shown --------------------------------------------


def test_candidate_links_are_grouped_under_their_section() -> None:
    links = [
        "Why my code was slow | https://video.example.org/watch?v=v2",
        "He actually did it | https://video.example.org/clip/c2",
        "Chat went wild | https://video.example.org/clip/c3",
        "Plain unsectioned item here | https://video.example.org/other",
    ]
    sections = {
        "https://video.example.org/watch?v=v2": ["Videos"],
        "https://video.example.org/clip/c2": ["Top community clips"],
        "https://video.example.org/clip/c3": ["Top community clips"],
    }
    current = "Why my code was slow He actually did it Chat went wild Plain unsectioned item here"
    shown = _analysis_text(current, links, "", sections) or ""
    assert "SOURCE LINKS (grouped by the page section each link appears in)" in shown
    videos = shown.index("[Section: Videos]")
    clips = shown.index("[Section: Top community clips]")
    assert shown.index("watch?v=v2") > videos
    assert shown.index("clip/c2") > clips and shown.index("clip/c3") > clips
    assert "[Not under a section heading]" in shown
    assert shown.index("/other") > shown.index("[Not under a section heading]")


def test_pages_without_sections_keep_the_flat_list() -> None:
    links = ["Why my code was slow | https://video.example.org/watch?v=v2"]
    shown = _analysis_text("Why my code was slow", links, "", {}) or ""
    assert shown.endswith("SOURCE LINKS\nWhy my code was slow | https://video.example.org/watch?v=v2")
    assert "[Section" not in shown


def test_the_agent_receives_the_sections_during_a_real_check(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.monitoring.llm_scope",
        lambda goal, overview: {"relevant_sections": ["Videos"], "reason": "Uploads."},
    )
    store = MonitorStore(str(tmp_path / "sections.db"))
    store.initialize()
    monitor = store.create_monitor("Tell me when the channel uploads a new video.", BASE)
    before = "Demo Channel Funniest moment ever He actually did it Why my code was slow"
    after = before + " Chat went wild Q and A stream highlights"
    links = [
        "Funniest moment ever | https://video.example.org/clip/c1",
        "He actually did it | https://video.example.org/clip/c2",
        "Chat went wild | https://video.example.org/clip/c3",
        "Why my code was slow | https://video.example.org/watch?v=v2",
        "Q and A stream highlights | https://video.example.org/watch?v=v3",
    ]
    sections = {
        "https://video.example.org/clip/c1": ["Top community clips"],
        "https://video.example.org/clip/c2": ["Top community clips"],
        "https://video.example.org/clip/c3": ["Top community clips"],
        "https://video.example.org/watch?v=v2": ["Videos"],
        "https://video.example.org/watch?v=v3": ["Videos"],
    }
    shown: list[str] = []

    def result(text: str) -> SentinelResult:
        return SentinelResult(
            goal="g", url=BASE, summary=text[:60], tool_used=True, model="test",
            content_hash=hash_content(text), page_text=text, source_links=links, link_sections=sections,
        )

    def assess(goal, previous, current):
        shown.append(current or "")
        # The stand-in agent follows the instructions: only the Videos shelf counts.
        return MeaningfulChangeAssessment(
            meaningful_change=True,
            summary="A new video was uploaded.",
            reason="Q and A stream highlights is a new upload.",
            action_required=True,
            changed_items=["Q and A stream highlights"],
            new_item_links=[{"title": "Q and A stream highlights", "url": "https://video.example.org/watch?v=v3"}],
        )

    def alert(goal, analysis):
        return ActionDecision(
            action_type="create_alert", human_loop_state="notification", summary=analysis.summary,
            reason=analysis.reason, user_notification=analysis.summary, requires_approval=False,
        )

    run_monitor_check(store, monitor["id"], run_fn=lambda g, u: result(before))
    outcome = run_monitor_check(
        store, monitor["id"], run_fn=lambda g, u: result(after), assess_fn=assess, action_fn=alert
    )
    assert "[Section: Videos]" in shown[0] and "[Section: Top community clips]" in shown[0]
    assert shown[0].index("watch?v=v3") > shown[0].index("[Section: Videos]")
    assert shown[0].index("clip/c3") > shown[0].index("[Section: Top community clips]")
    assert [link.url for link in outcome.new_item_links] == ["https://video.example.org/watch?v=v3"]


def test_tool_payload_sections_are_sanitised() -> None:
    assert _clean_link_sections({"https://a": ["Videos", "", None], "https://b": "not a list"}) == {
        "https://a": ["Videos"]
    }
    assert _clean_link_sections(None) == {}
    assert _clean_link_sections(["not", "a", "dict"]) == {}


def test_the_analysis_instructions_cover_provenance_and_rotating_sections() -> None:
    prompt = " ".join(ANALYSIS_PROMPT.split())
    assert "grouped under the heading of the page section" in prompt
    assert "credited to another account" in prompt
    assert "not new content from the monitored source" in prompt
    assert "different selection is not a new upload by the source" in prompt
