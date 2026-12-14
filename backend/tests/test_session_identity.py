"""Reading which account a signed-in page says it is. Never guessed."""

from app.services.session_identity import extract_account


def test_an_account_label_with_an_email_is_found() -> None:
    html = '<button aria-label="Google Account: Sanjana  (sanjana@example.com)"></button>'
    assert extract_account(html, "Welcome Home") == "sanjana@example.com"


def test_signed_in_as_and_greetings_name_the_person() -> None:
    assert extract_account("", "Signed in as flynn.r | Sign out | Settings") == "flynn.r"
    assert extract_account("", "Signed in as sanjana@example.com Sign out") == "sanjana@example.com"
    assert extract_account("", "Notice board Welcome back, student. Notices published by the office") == "student"
    assert extract_account("", "Hi, Sanjana! Your orders") == "Sanjana"


def test_a_stronger_signal_beats_a_weaker_one() -> None:
    html = '<a aria-label="Account menu: owner@college.edu"></a>'
    text = "Questions? write to registrar@college.edu. Welcome, guest"
    assert extract_account(html, text) == "owner@college.edu"


def test_the_site_talking_about_itself_is_not_the_users_account() -> None:
    assert extract_account("", "Contact us at support@example.com or info@example.com") is None
    assert extract_account("", "Hello world, this is a page. Hi there everyone") is None
    assert extract_account("", "Welcome to our store, enjoy") is None
    assert extract_account("", "Sign in to your account. Welcome, guest") is None


def test_a_stray_address_in_the_text_is_never_presented_as_the_account() -> None:
    # It could be anyone's: a footer, a quoted contact, another user's name.
    assert extract_account("", "Order confirmations are sent to jane.doe@college.edu") is None


def test_script_and_style_content_is_ignored() -> None:
    html = '<script>var a = "aria-label=\\"Account: x@y.com\\"";</script><style>.a{}</style>'
    assert extract_account(html, "A plain page with nothing about an account") is None
    assert extract_account(None, None) is None
