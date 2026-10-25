"""feature:mail test, retry, purge and release.

There was no way to tell whether a product's mail settings worked short of
asking for a reset link and waiting (G06-039). test sends one mail now and
says what the server answered; retry is the schedule that sends what lost
its retries; purge keeps the outbox from growing for ever; release sends a
batch of held mails once whoever held them says they can go.
"""

import smtplib
from datetime import timedelta

import pytest
from click.testing import CliRunner

from splent_framework.db import db
from splent_io.splent_feature_mail import outbox
from splent_io.splent_feature_mail import commands
from splent_io.splent_feature_mail.models import (
    FAILED,
    HELD,
    QUEUED,
    SENT,
    MailOutbox,
    utcnow,
)


@pytest.fixture
def mail(mail_app, smtp):
    with mail_app.app_context():
        db.session.query(MailOutbox).delete()
        db.session.commit()
        yield smtp
        db.session.rollback()
        db.session.query(MailOutbox).delete()
        db.session.commit()


def _rows():
    # The outbox writes on connections of its own, and the session's
    # transaction still sees the database as it was when it first read.
    db.session.rollback()
    return MailOutbox.query.order_by(MailOutbox.id).all()


def _queued(**values):
    message = outbox.Message("hub@example.org", ("ada@example.org",), "Hi", "Hello")
    mail_id = outbox.record(message, retryable=values.pop("retryable", True))
    with db.engine.begin() as connection:
        connection.execute(
            MailOutbox.__table__.update()
            .where(MailOutbox.__table__.c.id == mail_id)
            .values(**values)
        )
    return mail_id


def test_the_test_mail_goes_with_both_parts_and_says_where(mail):
    result = CliRunner().invoke(commands.test, ["ada@example.org"])

    assert result.exit_code == 0, result.output
    assert (
        "smtp.example.org:2525 (plain SMTP, no encryption; no login)" in result.output
    )
    assert "From hub@example.org" in result.output
    assert "Sent" in result.output
    text, html = mail.bodies()
    assert "test mail" in text and "<p>" in html
    (row,) = _rows()
    assert row.state == SENT


def test_a_test_mail_the_server_refuses_says_why_and_is_not_tried_again(mail):
    mail.refusals = [smtplib.SMTPAuthenticationError(535, b"bad login")]

    result = CliRunner().invoke(commands.test, ["ada@example.org"])

    assert result.exit_code == 1
    assert "SMTPAuthenticationError" in result.output
    (row,) = _rows()
    assert (row.state, row.attempts) == (FAILED, 1)


def test_a_test_mail_that_meets_no_server_is_failed_at_once(mail):
    mail.refusals = [ConnectionRefusedError(111, "Connection refused")]

    result = CliRunner().invoke(commands.test, ["ada@example.org"])

    assert result.exit_code == 1
    assert _rows()[0].state == FAILED


def test_retry_sends_what_lost_its_retries(mail):
    long_ago = utcnow() - timedelta(hours=1)
    lost = _queued(created_at=long_ago, last_attempt_at=long_ago, attempts=2)
    fresh = _queued(state=QUEUED)

    result = CliRunner().invoke(commands.retry, [])

    assert result.exit_code == 0, result.output
    assert "1 sent, 0 waiting for another attempt, 0 failed." in result.output
    states = {row.id: (row.state, row.attempts) for row in _rows()}
    assert states[lost] == (SENT, 3)
    assert states[fresh] == (QUEUED, 0)


def test_retry_with_failed_gives_the_failed_a_new_round(mail):
    failed = _queued(state=FAILED, attempts=6)
    with_link = _queued(state=FAILED, attempts=1, retryable=False)

    result = CliRunner().invoke(commands.retry, ["--failed"])

    assert result.exit_code == 0, result.output
    states = {row.id: row.state for row in _rows()}
    assert states == {failed: SENT, with_link: FAILED}


def test_retry_with_nothing_waiting(mail):
    result = CliRunner().invoke(commands.retry, [])
    assert result.exit_code == 0
    assert "Nothing waits." in result.output


def test_purge_keeps_the_days_the_product_says(mail, mail_app, monkeypatch):
    monkeypatch.setitem(mail_app.config, "MAIL_OUTBOX_KEEP_DAYS", 3)
    _queued(state=SENT, sent_at=utcnow() - timedelta(days=4))
    kept = _queued(state=SENT, sent_at=utcnow() - timedelta(days=2))

    result = CliRunner().invoke(commands.purge, [])

    assert result.exit_code == 0, result.output
    assert "Removed 1 mail(s) older than 3 days." in result.output
    assert [row.id for row in _rows()] == [kept]


def _held(tag, to="ada@example.org"):
    message = outbox.Message("hub@example.org", (to,), "Moved", "We moved.")
    return outbox.record(message, retryable=True, hold=tag)


def test_release_without_a_tag_lists_the_batches(mail):
    _held("rb2")
    _held("rb2", "bob@example.org")
    _held("later")

    result = CliRunner().invoke(commands.release, [])

    assert result.exit_code == 0, result.output
    assert "later: 1 mail(s) held" in result.output
    assert "rb2: 2 mail(s) held" in result.output
    assert {row.state for row in _rows()} == {HELD}
    assert mail.sent == []


def test_release_sends_its_batch_now(mail):
    one, two = _held("rb2"), _held("rb2", "bob@example.org")
    other = _held("later")
    mail.refusals = [smtplib.SMTPDataError(451, b"later")]

    result = CliRunner().invoke(commands.release, ["--tag", "rb2"])

    assert result.exit_code == 0, result.output
    assert (
        "Released 2 mail(s) held under rb2: 1 sent, 1 waiting for another "
        "attempt, 0 failed." in result.output
    )
    states = {row.id: (row.state, row.attempts) for row in _rows()}
    # The first was refused for now, and waits for the sweep as any other.
    assert states == {one: (QUEUED, 1), two: (SENT, 1), other: (HELD, 0)}


def test_release_dry_run_sends_nothing(mail):
    _held("rb2")

    result = CliRunner().invoke(commands.release, ["--tag", "rb2", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert "1 mail(s) held under rb2 would be sent." in result.output
    assert _rows()[0].state == HELD


def test_release_of_nothing_held_and_of_a_bad_tag(mail):
    assert "No mail is held." in CliRunner().invoke(commands.release, []).output
    result = CliRunner().invoke(commands.release, ["--tag", "rb2"])
    assert result.exit_code == 0
    assert "No mail is held under rb2." in result.output
    assert CliRunner().invoke(commands.release, ["--tag", "rb 2"]).exit_code == 2
