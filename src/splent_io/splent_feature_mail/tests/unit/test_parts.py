"""A mail's two parts carry the same links, and what is kept of a link.

A reader whose client shows only the text, or only the HTML, must be able
to follow every link, so an HTML part with links the text lacks (or the
other way round) is refused before anything goes. A link may carry a
token, so what the outbox keeps of one is its site, and an error never
quotes it.
"""

import pytest

from splent_io.splent_feature_mail.services import (
    LINK_REMOVED,
    _same_links,
    cut_links,
    html_from_text,
    links,
)

RESET = "https://hub.example.org/reset/Zm9vYmFyYmF6cXV4c2VjcmV0dG9rZW4"
TEXT = (
    "Someone asked to reset the password of your account. If it was you, "
    f"open this link within 60 minutes:\n\n{RESET}\n\nThe link works once."
)


def test_the_links_of_a_text_part():
    assert links(TEXT) == {RESET}
    assert links("See https://example.org/a, or (https://example.org/b).") == {
        "https://example.org/a",
        "https://example.org/b",
    }
    assert links("No link here.") == set()


def test_the_links_of_an_html_part_are_read_unescaped():
    html = '<a href="https://example.org/?a=1&amp;b=2">here</a>'
    assert links(html, html=True) == {"https://example.org/?a=1&b=2"}


def test_a_cut_link_keeps_its_site_and_nothing_that_opens_it():
    kept = cut_links(TEXT)
    assert "Zm9vYmFy" not in kept
    assert f"https://hub.example.org/{LINK_REMOVED}" in kept
    assert kept.startswith("Someone asked to reset")
    assert cut_links(None) is None


def test_an_html_part_from_the_text_carries_the_same_links():
    html = html_from_text(TEXT + "\nAnd https://example.org/?a=1&b=2 too.")
    assert links(html, html=True) == links(TEXT + "\nAnd https://example.org/?a=1&b=2")
    assert f'<a href="{RESET}">{RESET}</a>' in html
    assert html.count("<p>") == 3


def test_the_html_part_escapes_the_text():
    html = html_from_text('A <script>alert("x")</script> & "quotes"')
    assert "<script>" not in html
    assert "&lt;script&gt;" in html and "&amp;" in html


def test_parts_with_the_same_links_pass():
    _same_links(TEXT, html_from_text(TEXT))


def test_parts_with_different_links_are_refused_without_quoting_one():
    with pytest.raises(ValueError) as refused:
        _same_links(TEXT, "<p>Open your account page.</p>")
    message = str(refused.value)
    assert "1 only in the text, 0 only in the HTML" in message
    assert RESET not in message and "Zm9vYmFy" not in message
