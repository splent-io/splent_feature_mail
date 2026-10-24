"""TLS that checks the server, and the settings no product means.

smtplib without a context verifies neither the server's certificate nor
its name, so whoever sat between the app and the server read the login and
every reset link (A04-11). Both TLS ways now get
ssl.create_default_context(), and the one way to skip the check is
MAIL_TLS_VERIFY=false, in development with MailHog.
"""

import smtplib
import ssl

import pytest
from flask import Flask

from splent_io.splent_feature_mail import transport
from splent_io.splent_feature_mail.transport import MailSettingsError


def _app(profile="production", **config):
    app = Flask(__name__)
    app.config.update(
        {
            "DEBUG": profile == "development",
            "TESTING": profile == "testing",
            "MAIL_HOST": "smtp.example.org",
            "MAIL_PORT": 587,
            "MAIL_USE_TLS": False,
            "MAIL_USE_SSL": False,
            "MAIL_TLS_VERIFY": True,
            "MAIL_USERNAME": "",
            "MAIL_PASSWORD": "",
            "MAIL_TIMEOUT": 10,
        }
    )
    app.config.update(config)
    return app


def _checks_the_server(context: ssl.SSLContext) -> bool:
    return context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname


# ── The TLS context ──────────────────────────────────────────────────────────


def test_the_context_checks_the_certificate_and_the_name():
    with _app().app_context():
        assert _checks_the_server(transport.tls_context())


def test_starttls_is_given_the_checking_context(smtp):
    app = _app(MAIL_USE_TLS=True, MAIL_USERNAME="hub", MAIL_PASSWORD="secret")
    with app.app_context():
        transport.connect().close()

    (connection,) = smtp.connections
    assert connection.ssl is False
    assert _checks_the_server(connection.starttls_context)
    assert connection.login_as == "hub"


def test_ssl_from_the_start_is_given_the_checking_context(smtp):
    app = _app(MAIL_USE_SSL=True, MAIL_PORT=465)
    with app.app_context():
        transport.connect().close()

    (connection,) = smtp.connections
    assert connection.ssl is True
    assert connection.port == 465
    assert _checks_the_server(connection.context)
    assert connection.starttls_context is None


def test_plain_smtp_negotiates_nothing(smtp):
    with _app(MAIL_PORT=1025).app_context():
        transport.connect().close()

    (connection,) = smtp.connections
    assert connection.ssl is False and connection.starttls_context is None
    assert connection.login_as is None
    assert connection.timeout == 10


@pytest.mark.parametrize(
    "profile, mailhog",
    [("production", True), ("testing", True), ("development", False)],
)
def test_an_unchecked_certificate_is_refused_but_in_development_with_mailhog(
    profile, mailhog
):
    app = _app(profile, MAIL_TLS_VERIFY=False, MAIL_USE_TLS=True)
    if mailhog:
        app.config["MAILHOG_UI_HOST_PORT"] = "8025"
    with app.app_context(), pytest.raises(MailSettingsError, match="MailHog"):
        transport.tls_context()


def test_development_with_mailhog_may_skip_the_check():
    app = _app("development", MAIL_TLS_VERIFY=False, MAILHOG_UI_HOST_PORT="8025")
    with app.app_context():
        context = transport.tls_context()
    assert context.verify_mode == ssl.CERT_NONE
    assert context.check_hostname is False


def test_describing_the_settings_never_shows_the_password():
    app = _app(MAIL_USE_TLS=True, MAIL_USERNAME="hub", MAIL_PASSWORD="hunter2")
    with app.app_context():
        text = transport.describe_settings()
    assert "hunter2" not in text
    assert "STARTTLS, certificate checked" in text and "hub" in text


# ── What the start refuses ───────────────────────────────────────────────────


def test_tls_and_ssl_together_stop_the_start():
    with pytest.raises(MailSettingsError, match="both on"):
        transport.check_settings(_app(MAIL_USE_TLS=True, MAIL_USE_SSL=True))


@pytest.mark.parametrize("profile", ["production", "testing"])
def test_an_unchecked_certificate_stops_the_start_outside_development(profile):
    with pytest.raises(MailSettingsError, match="MAIL_TLS_VERIFY"):
        transport.check_settings(_app(profile, MAIL_TLS_VERIFY=False))


def test_development_may_start_with_an_unchecked_certificate():
    transport.check_settings(_app("development", MAIL_TLS_VERIFY=False))


def test_a_password_in_clear_stops_a_production_start():
    with pytest.raises(MailSettingsError, match="in clear"):
        transport.check_settings(_app(MAIL_USERNAME="hub", MAIL_PASSWORD="x"))


@pytest.mark.parametrize("encryption", ["MAIL_USE_TLS", "MAIL_USE_SSL"])
def test_a_login_over_tls_starts(encryption):
    transport.check_settings(_app(MAIL_USERNAME="hub", **{encryption: True}))


@pytest.mark.parametrize("profile", ["development", "testing"])
def test_a_login_in_clear_is_development_s_business(profile):
    transport.check_settings(_app(profile, MAIL_USERNAME="hub", MAIL_PORT=1025))


def test_production_on_the_development_defaults_is_logged(caplog):
    transport.check_settings(_app(MAIL_HOST="localhost", MAIL_PORT=1025))
    assert "development defaults" in caplog.text


# ── What another attempt cannot fix ──────────────────────────────────────────


@pytest.mark.parametrize(
    "error, permanent",
    [
        (smtplib.SMTPDataError(550, b"no such mailbox"), True),
        (smtplib.SMTPAuthenticationError(535, b"bad login"), True),
        (smtplib.SMTPSenderRefused(553, b"not yours", "hub@example.org"), True),
        (smtplib.SMTPDataError(451, b"try later"), False),
        (smtplib.SMTPRecipientsRefused({"a@x.org": (550, b"no")}), True),
        (
            smtplib.SMTPRecipientsRefused(
                {"a@x.org": (550, b"no"), "b@x.org": (450, b"later")}
            ),
            False,
        ),
        (smtplib.SMTPNotSupportedError("STARTTLS extension not supported"), True),
        (smtplib.SMTPServerDisconnected("gone"), False),
        (TimeoutError("timed out"), False),
        (ConnectionRefusedError(111, "refused"), False),
        (MailSettingsError("unchecked"), True),
    ],
)
def test_what_is_worth_another_attempt(error, permanent):
    assert transport.permanent(error) is permanent
