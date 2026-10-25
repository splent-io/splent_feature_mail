"""Every mail goes through the outbox, and none keeps a token.

MailService used to talk to the server and forget: a mail that could not
go left a warning in the log and nothing else, and nobody knew (A04-13). A
mail is now recorded first, with its state, its attempts and the last
error. One without a secret link is sent by the task runner (sync under
the tests) and retried; one whose link may carry a token is kept with its
links cut, sent once at once, and never again from the outbox.
"""

import smtplib
from datetime import timedelta

import pytest

from splent_framework.db import db
from splent_io.splent_feature_mail import outbox
from splent_io.splent_feature_mail.models import (
    FAILED,
    HELD,
    QUEUED,
    SENDING,
    SENT,
    MailOutbox,
    utcnow,
)
from splent_io.splent_feature_mail.services import (
    LINK_REMOVED,
    WITHHELD,
    MailService,
    html_from_text,
)

LINK = "https://hub.example.org/reset/c2VjcmV0LXRva2VuLXRoYXQtb3BlbnMtaXQ"
WITH_LINK = f"Open this link within an hour:\n\n{LINK}\n\nIt works once."
NOTICE = "The password of your account was just changed."


def _refusal(code):
    return smtplib.SMTPDataError(code, b"the server says no")


@pytest.fixture
def mail(mail_app, smtp):
    """A clean outbox in the app, with the fake server listening."""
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


def _only():
    (row,) = _rows()
    return row


# ── A mail without a secret: kept whole, sent in the background ──────────────


def test_a_notice_is_kept_and_sent(mail):
    assert MailService().send("ada@example.org", "Password changed", NOTICE) is True

    row = _only()
    assert (row.state, row.attempts, row.retryable) == (SENT, 1, True)
    assert row.body_text == NOTICE and row.sent_at is not None
    assert row.sender == "hub@example.org" and row.recipients == "ada@example.org"
    assert mail.bodies() == (NOTICE + "\n", None)


def test_several_recipients_and_a_reply_to(mail):
    MailService().send(
        ["ada@example.org", "bob@example.org"], "Hi", NOTICE, reply_to="team@x.org"
    )

    (message,) = mail.sent
    assert message["To"] == "ada@example.org, bob@example.org"
    assert message["Reply-To"] == "team@x.org"


def test_a_server_that_fails_now_and_then_is_tried_again(mail):
    mail.refusals = [_refusal(451), ConnectionResetError("reset")]

    assert MailService().send("ada@example.org", "Hi", NOTICE) is True

    row = _only()
    assert (row.state, row.attempts, row.last_error) == (SENT, 3, None)
    assert len(mail.sent) == 1


def test_a_server_that_never_takes_it_gives_up_after_the_last_attempt(mail):
    mail.refusals = [_refusal(451)] * outbox.MAX_ATTEMPTS

    assert MailService().send("ada@example.org", "Hi", NOTICE) is True

    row = _only()
    assert (row.state, row.attempts) == (FAILED, outbox.MAX_ATTEMPTS)
    assert row.last_error.startswith("SMTPDataError")
    assert mail.sent == []


def test_a_permanent_refusal_is_not_tried_again(mail):
    mail.refusals = [_refusal(550)]

    MailService().send("nobody@example.org", "Hi", NOTICE)

    row = _only()
    assert (row.state, row.attempts) == (FAILED, 1)


def test_a_notice_with_harmless_links_is_kept_whole_when_its_sender_says_so(mail):
    body = "Your tokens: https://hub.example.org/developer/tokens"
    MailService().send("ada@example.org", "Expiring", body, sensitive=False)

    row = _only()
    assert (row.state, row.retryable, row.body_text) == (SENT, True, body)


# ── A mail whose link may carry a token: cut, sent once, at once ─────────────


def test_a_link_reaches_the_reader_whole_and_is_kept_cut(mail):
    assert MailService().send("ada@example.org", "Reset", WITH_LINK) is True

    row = _only()
    assert (row.state, row.attempts, row.retryable) == (SENT, 1, False)
    assert LINK not in row.body_text and "c2VjcmV0" not in row.body_text
    assert f"https://hub.example.org/{LINK_REMOVED}" in row.body_text
    assert LINK in mail.bodies()[0]


def test_a_link_that_could_not_go_is_not_tried_again(mail):
    mail.refusals = [_refusal(451)]

    assert MailService().send("ada@example.org", "Reset", WITH_LINK) is False

    row = _only()
    assert (row.state, row.attempts, row.retryable) == (FAILED, 1, False)
    assert row.last_error.startswith("SMTPDataError")
    assert outbox.requeue(row.id) is False


def test_a_secret_body_is_not_kept_at_all(mail):
    MailService().send(
        "ada@example.org", "Code", "Your code is 491027.", sensitive=True
    )

    row = _only()
    assert (row.body_text, row.body_html, row.retryable) == (WITHHELD, None, False)
    assert "491027" in mail.bodies()[0]


def test_both_parts_carry_the_link_and_both_are_kept_cut(mail):
    MailService().send(
        "ada@example.org", "Reset", WITH_LINK, html=html_from_text(WITH_LINK)
    )

    text, html = mail.bodies()
    assert LINK in text and f'href="{LINK}"' in html
    row = _only()
    assert LINK not in row.body_html and LINK_REMOVED in row.body_html


def test_an_html_part_without_the_link_is_refused_and_nothing_is_kept(mail):
    with pytest.raises(ValueError, match="same links"):
        MailService().send("ada@example.org", "Reset", WITH_LINK, html="<p>Hi</p>")

    assert _rows() == [] and mail.sent == []


def test_a_header_with_a_line_break_is_refused_and_nothing_is_kept(mail):
    with pytest.raises(ValueError):
        MailService().send("ada@example.org", "Hi\nBcc: x@evil.org", NOTICE)

    assert _rows() == []


def test_no_recipient_sends_nothing(mail):
    assert MailService().send([], "Hi", NOTICE) is False
    assert _rows() == []


# ── The caller's transaction ─────────────────────────────────────────────────


def test_the_outbox_never_commits_what_the_caller_left_pending(mail):
    pending = MailOutbox(
        recipients="pending@example.org", sender="x@x.org", subject="p", body_text="p"
    )
    db.session.add(pending)
    db.session.flush()

    MailService().send("ada@example.org", "Hi", NOTICE)
    db.session.rollback()

    assert [row.recipients for row in _rows()] == ["ada@example.org"]


# ── When the outbox or the runner is not there ───────────────────────────────


def test_without_the_table_the_mail_still_goes(mail, monkeypatch):
    monkeypatch.setattr(outbox, "record", lambda *a, **k: None)

    assert MailService().send("ada@example.org", "Reset", WITH_LINK) is True
    assert len(mail.sent) == 1


def test_a_runner_that_cannot_take_it_leaves_it_to_one_attempt_now(mail, monkeypatch):
    import splent_framework.tasks as tasks

    def unreachable(*args, **kwargs):
        raise ConnectionError("no Redis")

    monkeypatch.setattr(tasks, "enqueue", unreachable)
    mail.refusals = [_refusal(451)]

    assert MailService().send("ada@example.org", "Hi", NOTICE) is True

    row = _only()
    assert (row.state, row.attempts) == (QUEUED, 1)


# ── Attempts that meet ───────────────────────────────────────────────────────


def _queued(**values):
    message = outbox.Message("hub@example.org", ("ada@example.org",), "Hi", NOTICE)
    mail_id = outbox.record(message, retryable=values.pop("retryable", True))
    if values:
        with db.engine.begin() as connection:
            connection.execute(
                MailOutbox.__table__.update()
                .where(MailOutbox.__table__.c.id == mail_id)
                .values(**values)
            )
    return mail_id


def test_a_mail_being_sent_is_not_sent_by_a_second_attempt(mail):
    mail_id = _queued(state=SENDING)

    assert outbox.attempt(mail_id) == outbox.SKIPPED
    assert mail.sent == []


def test_a_mail_sent_is_not_sent_again(mail):
    mail_id = _queued()
    assert outbox.attempt(mail_id) == SENT
    assert outbox.attempt(mail_id) == outbox.SKIPPED
    assert len(mail.sent) == 1


# ── The sweep ────────────────────────────────────────────────────────────────


def test_the_sweep_takes_what_waited_too_long_and_what_got_stuck(mail):
    long_ago = utcnow() - timedelta(hours=1)
    lost = _queued(created_at=long_ago, last_attempt_at=long_ago, attempts=2)
    stuck = _queued(state=SENDING, created_at=long_ago, last_attempt_at=long_ago)
    fresh = _queued()
    sending_now = _queued(state=SENDING, last_attempt_at=utcnow())

    assert outbox.due() == [lost, stuck]
    states = {row.id: row.state for row in _rows()}
    assert states[stuck] == QUEUED
    assert states[fresh] == QUEUED and states[sending_now] == SENDING


def test_a_mail_with_a_link_found_by_the_sweep_fails(mail):
    long_ago = utcnow() - timedelta(hours=1)
    mail_id = _queued(retryable=False, created_at=long_ago)

    assert outbox.attempt(mail_id) == FAILED
    assert "carried a link" in _only().last_error
    assert mail.sent == []


# ── A new round, discarding, purging ─────────────────────────────────────────


def test_only_a_failed_mail_that_can_be_sent_again_gets_a_new_round(mail):
    failed = _queued(state=FAILED, attempts=6)
    with_link = _queued(state=FAILED, attempts=1, retryable=False)
    sent = _queued(state=SENT)

    assert outbox.requeue(failed) is True
    assert outbox.requeue(with_link) is False
    assert outbox.requeue(sent) is False
    row = outbox.find(failed)
    assert (row.state, row.attempts) == (QUEUED, 0)


def test_discarding_leaves_what_is_on_its_way(mail):
    failed = _queued(state=FAILED)
    waiting = _queued()

    assert outbox.discard(failed) is True
    assert outbox.discard(waiting) is False
    assert [row.id for row in _rows()] == [waiting]


def test_purge_deletes_what_is_old_and_over(mail):
    old = utcnow() - timedelta(days=40)
    recent = utcnow() - timedelta(days=5)
    gone = [
        _queued(state=SENT, sent_at=old),
        _queued(state=FAILED, last_attempt_at=old, created_at=old),
    ]
    kept = [
        _queued(state=SENT, sent_at=recent),
        _queued(state=FAILED, last_attempt_at=recent),
        _queued(state=QUEUED, created_at=old),
    ]

    assert outbox.purge(30) == len(gone)
    assert [row.id for row in _rows()] == kept


def test_the_counts_by_state(mail):
    _queued(state=FAILED)
    _queued(state=FAILED)
    _queued(state=SENT)

    assert outbox.counts() == {HELD: 0, QUEUED: 0, SENDING: 0, SENT: 1, FAILED: 2}


# ── Held until their batch is released ───────────────────────────────────────


def test_a_held_mail_is_kept_whole_and_not_sent(mail):
    assert MailService().send("ada@example.org", "Moved", NOTICE, hold="rb2") is True

    row = _only()
    assert (row.state, row.hold_tag, row.attempts) == (HELD, "rb2", 0)
    assert (row.body_text, row.retryable) == (NOTICE, True)
    assert mail.sent == []


def test_nothing_sends_a_held_mail_before_its_release(mail):
    """Not the sweep, however long it waited, nor an attempt."""
    MailService().send("ada@example.org", "Moved", NOTICE, hold="rb2")
    long_ago = utcnow() - timedelta(days=30)
    mail_id = _only().id
    with db.engine.begin() as connection:
        connection.execute(
            MailOutbox.__table__.update()
            .where(MailOutbox.__table__.c.id == mail_id)
            .values(created_at=long_ago)
        )

    assert outbox.due() == []
    assert outbox.attempt(mail_id) == outbox.SKIPPED
    assert outbox.requeue(mail_id) is False
    assert outbox.discard(mail_id) is False
    assert outbox.purge(1) == 0
    assert _only().state == HELD and mail.sent == []


def test_a_release_queues_its_batch_and_no_other(mail):
    first = MailService().send("ada@example.org", "One", NOTICE, hold="rb2")
    MailService().send("bob@example.org", "Two", NOTICE, hold="rb2")
    MailService().send("eve@example.org", "Three", NOTICE, hold="later")
    assert first is True
    assert outbox.held() == {"later": 1, "rb2": 2}

    released = outbox.release("rb2")

    states = {row.recipients: (row.state, row.hold_tag) for row in _rows()}
    assert len(released) == 2
    assert states == {
        "ada@example.org": (QUEUED, "rb2"),
        "bob@example.org": (QUEUED, "rb2"),
        "eve@example.org": (HELD, "later"),
    }
    # A second release finds nothing held under it.
    assert outbox.release("rb2") == []
    assert outbox.held() == {"later": 1}


def test_a_mail_with_a_secret_link_cannot_be_held(mail):
    """A held mail is sent from the outbox, which never keeps a token."""
    with pytest.raises(ValueError, match="sensitive=False"):
        MailService().send("ada@example.org", "Reset", WITH_LINK, hold="rb2")
    with pytest.raises(ValueError):
        MailService().send(
            "ada@example.org", "Reset", NOTICE, hold="rb2", sensitive=True
        )
    assert _rows() == []
    # Harmless links, said so, can wait.
    MailService().send("ada@example.org", "See", WITH_LINK, hold="rb2", sensitive=False)
    assert _only().state == HELD


@pytest.mark.parametrize("tag", ["", "rb 2", "rb2;", "x" * 65, "ñ"])
def test_a_batch_is_named_by_a_plain_tag(mail, tag):
    with pytest.raises(ValueError, match="letters, digits"):
        MailService().send("ada@example.org", "Moved", NOTICE, hold=tag)
    assert _rows() == []


def test_a_mail_to_hold_without_the_outbox_is_not_sent(mail, monkeypatch):
    """Sending it at once, as a mail does without the table, would not
    hold it."""
    monkeypatch.setattr(outbox, "record", lambda *args, **kwargs: None)

    assert MailService().send("ada@example.org", "Moved", NOTICE, hold="rb2") is False
    assert mail.sent == []
