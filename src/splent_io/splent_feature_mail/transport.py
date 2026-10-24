"""How a message reaches the SMTP server, and what the settings may be.

Three ways to connect, as MAIL_USE_TLS and MAIL_USE_SSL say:

- plain SMTP, which is what MailHog speaks in development;
- STARTTLS on a plain connection (MAIL_USE_TLS, the submission port 587);
- TLS from the first byte (MAIL_USE_SSL, port 465).

Both TLS ways verify the server's certificate and its name, with
``ssl.create_default_context()``. smtplib without a context verifies
neither, so whoever sat between the app and the server read MAIL_USERNAME,
MAIL_PASSWORD and every reset link. MAIL_TLS_VERIFY=false turns the check
off, and only in development with MailHog: the start refuses it anywhere
else, and so does every attempt.

check_settings runs when the feature starts, after the framework has typed
each MAIL_* key from [tool.splent.config_schema], and stops the start on
the combinations no product means. In production a password sent in clear
is one of them.
"""

import logging
import smtplib
import ssl

from flask import current_app

logger = logging.getLogger(__name__)

#: Seconds each exchange with the server may take, unless MAIL_TIMEOUT says.
DEFAULT_TIMEOUT = 10

# Where nothing leaves the machine: the defaults, MailHog's address.
_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


class MailSettingsError(RuntimeError):
    """The MAIL_* settings cannot send mail the way the product runs."""


def is_development(app) -> bool:
    """The development profile: DEBUG on, and not the tests."""
    return bool(app.config.get("DEBUG")) and not app.config.get("TESTING")


def is_production(app) -> bool:
    return not app.config.get("DEBUG") and not app.config.get("TESTING")


def mailhog_installed(app) -> bool:
    """Whether splent_feature_mailhog set the transport. It loads after this
    feature, so this is asked when a mail goes, not at the start."""
    return app.config.get("MAILHOG_UI_HOST_PORT") is not None


def check_settings(app) -> None:
    """Stop the start on MAIL_* settings no product means.

    - MAIL_USE_TLS and MAIL_USE_SSL together: they are two ways of doing
      the same, and smtplib cannot do both.
    - MAIL_TLS_VERIFY=false outside development.
    - In production, a MAIL_USERNAME with neither TLS nor SSL: the password
      would cross the network in clear.

    In production the development defaults (a server on this machine, port
    1025) are logged, since mail goes nowhere with them.
    """
    config = app.config
    if config.get("MAIL_USE_TLS") and config.get("MAIL_USE_SSL"):
        raise MailSettingsError(
            "MAIL_USE_TLS (STARTTLS, port 587) and MAIL_USE_SSL (TLS from the "
            "start, port 465) are both on. Set the one the server speaks."
        )
    if config.get("MAIL_TLS_VERIFY") is False and not is_development(app):
        raise MailSettingsError(
            "MAIL_TLS_VERIFY is false outside development. The server's "
            "certificate is always checked there; fix the certificate or "
            "MAIL_HOST instead."
        )
    if not is_production(app):
        return
    if (
        config.get("MAIL_USERNAME")
        and not config.get("MAIL_USE_TLS")
        and not config.get("MAIL_USE_SSL")
    ):
        raise MailSettingsError(
            "MAIL_USERNAME is set but neither MAIL_USE_TLS nor MAIL_USE_SSL "
            "is on, so the password would cross the network in clear. Turn "
            "on the one the server speaks."
        )
    if (
        str(config.get("MAIL_HOST") or "").strip() in _LOCAL_HOSTS
        and str(config.get("MAIL_PORT")) == "1025"
    ):
        logger.warning(
            "mail: MAIL_HOST and MAIL_PORT are the development defaults "
            "(MailHog on this machine), so no mail leaves it. Set them in the "
            "deployment's .env."
        )


def tls_context(app=None) -> ssl.SSLContext:
    """The context both TLS ways use: the system's trusted certificates, and
    the server's name checked against its certificate.

    Raises MailSettingsError for MAIL_TLS_VERIFY=false anywhere but in
    development with MailHog.
    """
    app = app or current_app
    context = ssl.create_default_context()
    if app.config.get("MAIL_TLS_VERIFY") is False:
        if not (is_development(app) and mailhog_installed(app)):
            raise MailSettingsError(
                "MAIL_TLS_VERIFY=false is only allowed in development with MailHog."
            )
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    return context


def describe_settings(app=None) -> str:
    """Where mail goes and how, for an operator: never the password."""
    config = (app or current_app).config
    if config.get("MAIL_USE_SSL"):
        mode = "TLS from the start"
    elif config.get("MAIL_USE_TLS"):
        mode = "STARTTLS"
    else:
        mode = "plain SMTP, no encryption"
    if config.get("MAIL_USE_SSL") or config.get("MAIL_USE_TLS"):
        mode += (
            ", certificate not checked"
            if config.get("MAIL_TLS_VERIFY") is False
            else ", certificate checked"
        )
    who = config.get("MAIL_USERNAME") or "no login"
    return f"{config.get('MAIL_HOST')}:{config.get('MAIL_PORT')} ({mode}; {who})"


def connect(app=None) -> smtplib.SMTP:
    """An open, logged-in connection to the server, the way the settings say."""
    app = app or current_app
    config = app.config
    host = config.get("MAIL_HOST")
    port = int(config.get("MAIL_PORT") or 0)
    timeout = int(config.get("MAIL_TIMEOUT") or DEFAULT_TIMEOUT)
    use_ssl = bool(config.get("MAIL_USE_SSL"))
    use_tls = bool(config.get("MAIL_USE_TLS"))
    context = tls_context(app) if use_ssl or use_tls else None
    if use_ssl:
        smtp = smtplib.SMTP_SSL(host, port, timeout=timeout, context=context)
    else:
        smtp = smtplib.SMTP(host, port, timeout=timeout)
    try:
        if use_tls and not use_ssl:
            smtp.starttls(context=context)
        username = config.get("MAIL_USERNAME") or ""
        if username:
            smtp.login(username, config.get("MAIL_PASSWORD") or "")
    except BaseException:
        smtp.close()
        raise
    return smtp


def deliver(message, app=None) -> None:
    """Hand ``message`` (an EmailMessage) to the server. Raises what smtplib
    or the TLS handshake raised."""
    smtp = connect(app)
    try:
        smtp.send_message(message)
    finally:
        try:
            smtp.quit()
        except (smtplib.SMTPException, OSError):
            smtp.close()


def permanent(error: BaseException) -> bool:
    """Whether trying again cannot help: the server refused for good (a 5xx
    answer, every recipient refused) or cannot do what the settings ask
    (no STARTTLS), or the settings refuse the attempt. A dropped connection,
    a timeout and a 4xx answer are worth another try."""
    if isinstance(error, MailSettingsError):
        return True
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        codes = [code for code, _ in error.recipients.values()]
        return bool(codes) and all(code >= 500 for code in codes)
    if isinstance(error, smtplib.SMTPResponseException):
        return error.smtp_code >= 500
    return isinstance(error, smtplib.SMTPNotSupportedError)
