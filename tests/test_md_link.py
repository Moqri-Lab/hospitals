"""_md_link's output is pasted straight into CATALOG.md, so it must stay a valid
CommonMark link even when the URL has whitespace or the link text has brackets."""

from hpthub.site import _md_link


def test_a_plain_url_and_text_round_trip():
    assert _md_link("https://a.org/x.csv", "t") == "[t](<https://a.org/x.csv>)"


def test_an_empty_url_gives_an_empty_string():
    assert _md_link("", "t") == ""


def test_a_url_with_a_space_is_wrapped_in_angle_brackets():
    assert _md_link("https://h/a b(1).csv", "t") == "[t](<https://h/a b(1).csv>)"


def test_a_literal_angle_bracket_in_the_url_is_percent_encoded():
    assert _md_link("https://h/<a>.csv", "t") == "[t](<https://h/%3Ca%3E.csv>)"


def test_brackets_in_the_link_text_are_escaped():
    assert _md_link("https://a.org/x.csv", "[City] Hospital") == "[\\[City\\] Hospital](<https://a.org/x.csv>)"
