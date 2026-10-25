"""The outbox's screen: what failed, what waits, and sending one again.

A mail that could not go used to leave a warning in a log nobody read. An
administrator now sees each one with its reason on /admin/mail, sends it
again once the reason is fixed, or discards it. One that carried a link is
listed but cannot be sent again, since its link was not kept.
"""

import pytest

from splent_framework.db import db
from flask_login import login_user
from splent_framework.nav.menu_registry import LAYOUT_MENU_CONFIG, menu_sections
from splent_io.splent_feature_auth.models import User
from splent_io.splent_feature_mail import outbox
from splent_io.splent_feature_mail.models import FAILED, QUEUED, SENT, MailOutbox

OUTBOX_URL = "/admin/mail"


def _sign_in(client, email, password):
    client.post("/login", data={"email": email, "password": password})


@pytest.fixture
def accounts(test_client, mail_app):
    with mail_app.app_context():
        db.session.add(
            User(email="boss@example.com", password="boss12345", role="admin")
        )
        db.session.add(User(email="reader@example.com", password="reader123"))
        db.session.commit()
    return test_client


@pytest.fixture
def boss(accounts, in_english):
    _sign_in(accounts, "boss@example.com", "boss12345")
    return accounts


@pytest.fixture
def in_english(test_client, test_app, monkeypatch):
    supported = list(test_app.config.get("BABEL_SUPPORTED_LOCALES") or ["en"])
    if "en" not in supported:
        monkeypatch.setitem(
            test_app.config, "BABEL_SUPPORTED_LOCALES", [*supported, "en"]
        )
    with test_client.session_transaction() as session:
        session["locale"] = "en"
    return test_client


def _mail(app, **values):
    with app.app_context():
        message = outbox.Message("hub@example.org", ("ada@example.org",), "Hi", "Hello")
        mail_id = outbox.record(message, retryable=values.pop("retryable", True))
        with db.engine.begin() as connection:
            connection.execute(
                MailOutbox.__table__.update()
                .where(MailOutbox.__table__.c.id == mail_id)
                .values(**values)
            )
        return mail_id


def _state(app, mail_id):
    with app.app_context():
        row = db.session.get(MailOutbox, mail_id)
        return None if row is None else row.state


def test_the_screen_is_for_administrators_only(accounts):
    assert accounts.get(OUTBOX_URL).status_code in (302, 401)
    _sign_in(accounts, "reader@example.com", "reader123")
    assert accounts.get(OUTBOX_URL).status_code == 403


def test_it_lists_what_failed_and_what_waits(boss, mail_app):
    _mail(
        mail_app, state=FAILED, attempts=6, last_error="SMTPDataError: (451, 'later')"
    )
    _mail(
        mail_app, state=FAILED, attempts=1, retryable=False, last_error="TimeoutError"
    )
    _mail(mail_app, state=QUEUED, attempts=2, last_error="ConnectionResetError")
    _mail(mail_app, state=SENT, attempts=1)

    page = boss.get(OUTBOX_URL).get_data(as_text=True)

    assert "1 sent, 1 on their way, 2 failed." in page
    assert "SMTPDataError: (451, &#39;later&#39;)" in page
    assert "ConnectionResetError" in page
    assert page.count("Send again") == 1
    assert "Carried a link" in page


def test_it_lists_the_batches_held(boss, mail_app):
    with mail_app.app_context():
        message = outbox.Message("hub@example.org", ("ada@example.org",), "Hi", "Hello")
        outbox.record(message, retryable=True, hold="rb2")
        outbox.record(message, retryable=True, hold="rb2")

    page = boss.get(OUTBOX_URL).get_data(as_text=True)

    assert "2 held." in page
    assert "<code>rb2</code>" in page
    assert "<code>splent feature:mail release --tag rb2</code>" in page


def test_an_empty_outbox_says_so(boss):
    page = boss.get(OUTBOX_URL).get_data(as_text=True)
    assert "No mail has failed." in page
    assert "No mail is waiting for another attempt." in page


def test_sending_again_starts_a_new_round(boss, mail_app, smtp):
    mail_id = _mail(mail_app, state=FAILED, attempts=6)

    response = boss.post(f"{OUTBOX_URL}/{mail_id}/retry")

    assert response.status_code == 302
    assert _state(mail_app, mail_id) == SENT
    assert len(smtp.sent) == 1


def test_a_mail_with_a_link_is_not_sent_again(boss, mail_app, smtp):
    mail_id = _mail(mail_app, state=FAILED, attempts=1, retryable=False)

    page = boss.post(f"{OUTBOX_URL}/{mail_id}/retry", follow_redirects=True)

    assert "cannot be sent again" in page.get_data(as_text=True)
    assert _state(mail_app, mail_id) == FAILED
    assert smtp.sent == []


def test_discarding_forgets_a_failed_mail(boss, mail_app):
    mail_id = _mail(mail_app, state=FAILED)
    waiting = _mail(mail_app, state=QUEUED, attempts=1)

    boss.post(f"{OUTBOX_URL}/{mail_id}/discard")
    boss.post(f"{OUTBOX_URL}/{waiting}/discard")

    assert _state(mail_app, mail_id) is None
    assert _state(mail_app, waiting) == QUEUED


def test_an_unknown_mail_is_a_404(boss):
    assert boss.post(f"{OUTBOX_URL}/999999/retry").status_code == 404


def _admin_entries(app, email):
    with app.test_request_context("/"):
        login_user(User.query.filter_by(email=email).first())
        sections = {s["key"]: s["entries"] for s in menu_sections()}
    return {e["key"]: e for e in sections.get("admin", [])}


def test_the_entry_counts_the_failures_for_administrators(
    accounts, mail_app, monkeypatch
):
    monkeypatch.setitem(mail_app.config, LAYOUT_MENU_CONFIG, {})
    assert _admin_entries(mail_app, "boss@example.com")["mail_outbox"]["badge"] is None

    _mail(mail_app, state=FAILED)
    _mail(mail_app, state=FAILED)

    entry = _admin_entries(mail_app, "boss@example.com")["mail_outbox"]
    assert entry["badge"] == 2
    assert entry["url"] == OUTBOX_URL
    assert "mail_outbox" not in _admin_entries(mail_app, "reader@example.com")
