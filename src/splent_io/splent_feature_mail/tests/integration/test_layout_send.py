"""MAIL_LAYOUT: what MailService.send adds to a mail written as text alone."""

import pytest

from splent_framework.db import db
from splent_io.splent_feature_mail import layout
from splent_io.splent_feature_mail.models import MailOutbox
from splent_io.splent_feature_mail.services import (
    LINK_REMOVED,
    WITHHELD,
    MailService,
    links,
)

LINK = "https://hub.example.org/reset/c2VjcmV0LXRva2VuLXRoYXQtb3BlbnMtaXQ"
NOTICE = "The password of your account was just changed.\n\nWhen: today"


@pytest.fixture
def mail(mail_app, smtp, monkeypatch):
    monkeypatch.setitem(mail_app.config, "SITE_NAME", "Hub")
    monkeypatch.setitem(mail_app.config, "THEME_TOKENS", {"primary": "#287FB9"})
    with mail_app.app_context():
        db.session.query(MailOutbox).delete()
        db.session.commit()
        yield smtp
        db.session.rollback()
        db.session.query(MailOutbox).delete()
        db.session.commit()


def _row():
    db.session.rollback()
    (row,) = MailOutbox.query.all()
    return row


def test_off_by_default_the_text_goes_alone(mail):
    MailService().send("ada@example.org", "Changed", NOTICE)
    assert mail.bodies() == (NOTICE + "\n", None)


def test_branded_adds_an_html_part_and_leaves_the_text(mail, mail_app, monkeypatch):
    monkeypatch.setitem(mail_app.config, "MAIL_LAYOUT", "branded")
    MailService().send("ada@example.org", "Changed", NOTICE)
    text, html = mail.bodies()
    assert text == NOTICE + "\n"
    assert "background:#287FB9" in html and ">Hub</td>" in html
    assert "<title>Changed</title>" in html
    assert ">Hub</td>" in _row().body_html


def test_a_link_reaches_the_reader_in_both_parts_and_is_kept_cut(
    mail, mail_app, monkeypatch
):
    monkeypatch.setitem(mail_app.config, "MAIL_LAYOUT", "branded")
    MailService().send("ada@example.org", "Reset", f"Reset it:\n\nOpen: {LINK}")
    text, html = mail.bodies()
    assert links(html, html=True) == links(text) == {LINK}
    assert 'class="mail-button"' in html
    row = _row()
    assert LINK not in row.body_html and LINK_REMOVED in row.body_html


def test_a_secret_mail_keeps_nothing_of_its_body(mail, mail_app, monkeypatch):
    monkeypatch.setitem(mail_app.config, "MAIL_LAYOUT", "branded")
    MailService().send(
        "ada@example.org", "Code", "Your code is 491027.", sensitive=True
    )
    row = _row()
    assert (row.body_text, row.body_html) == (WITHHELD, None)
    text, html = mail.bodies()
    assert "491027" in text and "491027" in html


def test_an_html_part_its_sender_wrote_is_left_as_it_is(mail, mail_app, monkeypatch):
    monkeypatch.setitem(mail_app.config, "MAIL_LAYOUT", "branded")
    MailService().send("ada@example.org", "Hi", "Hello.", html="<p>Hello.</p>")
    assert mail.bodies()[1].strip() == "<p>Hello.</p>"


def test_a_layout_that_fails_never_stops_the_mail(mail, mail_app, monkeypatch):
    monkeypatch.setitem(mail_app.config, "MAIL_LAYOUT", "branded")

    def broken(*args, **kwargs):
        raise RuntimeError("template gone")

    monkeypatch.setattr(layout, "render", broken)
    assert MailService().send("ada@example.org", "Changed", NOTICE) is True
    assert mail.bodies() == (NOTICE + "\n", None)
