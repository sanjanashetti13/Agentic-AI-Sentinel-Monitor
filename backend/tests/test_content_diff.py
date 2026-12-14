from app.tools.content_diff import (
    extract_goal_match,
    observation_texts_equivalent,
    summarize_text_change,
)


def test_summarize_deadline_change() -> None:
    summary = summarize_text_change(
        "Application deadline: September 14",
        "Application deadline: September 18",
    )
    assert "September 14" in summary
    assert "September 18" in summary


def test_summarize_identical_content() -> None:
    assert (
        summarize_text_change(
            "Application deadline: September 14",
            "Application deadline: September 14",
        )
        == "No meaningful content change."
    )


def test_equivalent_observations_ignore_counters_but_keep_dates_and_prices() -> None:
    assert observation_texts_equivalent(
        "Weekly briefing Alpha protocol 47",
        "Weekly briefing Alpha protocol 52",
    )
    assert observation_texts_equivalent(
        "Story views: 1,200",
        "Story views: 9",
    )
    assert not observation_texts_equivalent(
        "Weekly briefing Alpha protocol",
        "Weekly briefing Beta protocol",
    )
    assert not observation_texts_equivalent(
        "Price is $19",
        "Price is $29",
    )
    assert not observation_texts_equivalent(
        "Application deadline: September 20, 2026",
        "Application deadline: September 18, 2026",
    )


def test_large_change_is_split_without_dropping_text() -> None:
    from app.tools.content_diff import ASSESSMENT_BATCH_CHARS, assessment_payloads

    previous = "Stable introduction."
    sentences = [
        f"Section reports a distinct finding about topic{index}."
        for index in range(80)
    ]
    current = previous + " " + " ".join(sentences)
    payloads = assessment_payloads(previous, current)
    assert payloads
    assert all(
        len(item.previous_text) + len(item.current_text) <= ASSESSMENT_BATCH_CHARS
        for item in payloads
    )
    combined = "\n".join(item.current_text for item in payloads)
    assert "topic0" in combined
    assert "topic79" in combined


def test_equivalent_observations_ignore_whitespace_and_clocks() -> None:
    assert observation_texts_equivalent(
        "Application deadline: September 20, 2026  12:01:09",
        "Application deadline: September 20, 2026 12:01:41",
    )
    assert not observation_texts_equivalent(
        "Application deadline: September 20, 2026",
        "Application deadline: December 31, 2026",
    )


def test_change_record_does_not_decide_a_named_goal() -> None:
    from app.tools.content_diff import describe_observation_change

    appeared = describe_observation_change(
        "User was banned ABCDEFGH",
        "Sanjana, callout for Sanjana",
    )
    assert "Sanjana" in appeared
    assert "meaningful" not in appeared.lower()

    same = describe_observation_change(
        "Sanjana, callout for Sanjana",
        "Sanjana, callout for Sanjana",
    )
    assert same == "The normalized observations are the same."


def test_change_record_reports_text_without_a_paper_rule() -> None:
    from app.tools.content_diff import describe_observation_change

    username = describe_observation_change(
        "Submitted by taesiri - LongCat-DeepResearch Technical Report - 31 authors",
        "Submitted by otheruser - LongCat-DeepResearch Technical Report - 31 authors",
    )
    assert "otheruser" in username
    assert "Added item ids" not in username

    title = describe_observation_change(
        "Submitted by taesiri - LongCat-DeepResearch Technical Report - 31 authors",
        "Submitted by taesiri - LongCat-DeepResearch Technical Report - 31 authors "
        "Submitted by shayekh - PlaylistEval: Can Video-Language Judges Be Trusted - 2 authors",
    )
    assert "PlaylistEval" in title


def test_my_name_is_extracts_the_proper_name_not_nearby_words() -> None:
    match = extract_goal_match(
        "Let me know when my name is called out. My name is Sanjana and my name can be called out at any moment",
        "Waiting",
        "Sanjana, callout for Sanjana User was banned",
    )
    assert match.targets == ["Sanjana"]
    assert match.signal == "appeared"


def test_name_which_is_extracts_the_name() -> None:
    match = extract_goal_match(
        "Let me know if the webpage calls my name which is Sanjana. "
        "It has to be for the interview. If I'm called for anything else, "
        "it should not be shown",
        "Waiting",
        "Hey Sanjana! Your restaurant booking has been done successfully!",
    )
    assert match.targets == ["Sanjana"]
    assert "which" not in match.targets


def test_quoted_name_is_extracted_without_trailing_quote() -> None:
    match = extract_goal_match(
        "Tell me when the update comes with name 'Sanjana'",
        "Update: Sanjana",
        "Update: sunset",
    )
    assert match.targets == ["Sanjana"]
    assert match.signal == "disappeared"
    assert match.previous_contains["Sanjana"] is True
    assert match.current_contains["Sanjana"] is False

