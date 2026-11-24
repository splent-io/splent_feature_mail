"""The branded HTML part, built from a text alone."""

import pytest

from splent_io.splent_feature_mail.layout import (
    DEFAULT_PRIMARY,
    branded_html,
    primary_colour,
)
from splent_io.splent_feature_mail.services import links

GO = "https://spark.example.org/sessions/20"
TEXT = f"""Your session on Spark 1 ends at 17:30.

What comes after is free. You can extend it:
+30 min, until 18:00

What: acme/model-7b
Where: Spark 1
Memory: 40 GB

Extend: {GO}
"""


def _html(text=TEXT, **kw):
    kw.setdefault("site", "Spark lab")
    kw.setdefault("colour", "#0078d4")
    kw.setdefault("address", "spark.example.org")
    kw.setdefault("fallback", "If the button does not work, open this address:")
    return branded_html("Your session ends in 15 min", text, **kw)


def test_the_html_carries_exactly_the_text_links():
    assert links(_html(), html=True) == links(TEXT) == {GO}
    many = "See https://a.example.org/x, (https://b.example.org/y).\n\nOpen: https://c.example.org/z."
    assert links(_html(many), html=True) == links(many)


def test_a_label_and_a_link_is_a_button():
    html = _html()
    assert f'href="{GO}" class="mail-button"' in html
    assert ">Extend</a>" in html
    assert "background:#0078d4" in html
    assert "If the button does not work, open this address:" in html


def test_fields_are_a_table_and_paragraphs_stay_paragraphs():
    html = _html()
    assert ">What</td>" in html and ">acme/model-7b</td>" in html
    assert "You can extend it:<br>\n+30 min, until 18:00" in html


def test_a_traceback_keeps_its_lines_in_a_fixed_font():
    trace = 'Boom\n\nTraceback (most recent call last):\n  File "x.py", line 1\nValueError: no'
    html = _html(trace)
    assert '<pre class="mail-code"' in html
    assert "  File &quot;x.py&quot;, line 1" in html


def test_everything_from_the_text_is_escaped():
    html = _html(
        'Hi <script>alert("x")</script> & co\n\nNote: <b>bold</b>', site="<Lab>"
    )
    assert "<script>" not in html and "<b>bold" not in html and "<Lab>" not in html
    assert "&lt;script&gt;" in html and "&amp; co" in html and "&lt;Lab&gt;" in html


def test_the_subject_is_the_title_and_the_foot_is_no_link():
    html = branded_html(
        'Ends <soon> & "now"',
        "Plain.",
        site="Spark lab",
        address="spark.example.org",
        sent_by="Sent by Spark lab",
    )
    assert "<title>Ends &lt;soon&gt; &amp; &quot;now&quot;</title>" in html
    assert "Sent by Spark lab &middot; spark.example.org" in html
    assert links(html, html=True) == set()


@pytest.mark.parametrize(
    "tokens, colour",
    [
        ({"primary": "#0078d4"}, "#0078d4"),
        ('{"primary": "#287FB9"}', "#287FB9"),
        ({"primary": "red; background:url(x)"}, DEFAULT_PRIMARY),
        ("not json", DEFAULT_PRIMARY),
        (None, DEFAULT_PRIMARY),
        ({}, DEFAULT_PRIMARY),
    ],
)
def test_the_colour_comes_from_the_theme_tokens(tokens, colour):
    assert primary_colour(tokens) == colour


def test_a_colour_that_is_not_hex_never_reaches_the_css():
    assert "url(x)" not in _html(colour="red;background:url(x)")
