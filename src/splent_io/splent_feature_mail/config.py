"""mail feature configuration.

Injects SMTP/email environment variables into Flask app.config so the
MailService can send mail through any SMTP server. Defaults target MailHog
(host=localhost, port=1025, no TLS/auth) so development works out of the box;
set real values in the product's .env for production.

[tool.splent.config_schema] in pyproject.toml declares each one's type and
range. A framework that reads it (1.22.0 and later) resolves them right
after inject_config, so a value of the wrong type (a port that is not a
number) stops the start there, naming the key. transport.check_settings
then refuses the combinations no product means, when the feature starts.

To regenerate from source code: splent feature:inject-config splent_feature_mail
"""

import os

from splent_io.splent_feature_mail.transport import DEFAULT_TIMEOUT

#: Days a mail sent, or given up on, stays in the outbox before purge.
DEFAULT_KEEP_DAYS = 30


def _flag(value, default: bool) -> bool:
    """product:env writes TOML booleans as "true"/"false"; accept those and
    the usual spellings, like every other SPLENT feature does. Anything else
    keeps the default."""
    text = str(value or "").strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    return default


def _whole(value, default: int) -> int:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    return number if number > 0 else default


def inject_config(app):
    # setdefault: respect anything the product/.env already set; only fill gaps.
    app.config.setdefault("MAIL_HOST", os.getenv("MAIL_HOST", "localhost"))
    app.config.setdefault("MAIL_PORT", int(os.getenv("MAIL_PORT", "1025")))
    # STARTTLS on a plain connection, the submission port 587.
    app.config.setdefault("MAIL_USE_TLS", _flag(os.getenv("MAIL_USE_TLS"), False))
    # TLS from the first byte, port 465. Not together with MAIL_USE_TLS.
    app.config.setdefault("MAIL_USE_SSL", _flag(os.getenv("MAIL_USE_SSL"), False))
    # Whether either TLS checks the server's certificate and name. Off only
    # in development with MailHog (transport.tls_context).
    app.config.setdefault("MAIL_TLS_VERIFY", _flag(os.getenv("MAIL_TLS_VERIFY"), True))
    app.config.setdefault("MAIL_USERNAME", os.getenv("MAIL_USERNAME", ""))
    app.config.setdefault("MAIL_PASSWORD", os.getenv("MAIL_PASSWORD", ""))
    app.config.setdefault("MAIL_FROM", os.getenv("MAIL_FROM", "no-reply@localhost"))
    # Seconds each exchange with the server may take.
    app.config.setdefault(
        "MAIL_TIMEOUT", _whole(os.getenv("MAIL_TIMEOUT"), DEFAULT_TIMEOUT)
    )
    # Days a mail sent or given up on stays in the outbox (feature:mail purge).
    app.config.setdefault(
        "MAIL_OUTBOX_KEEP_DAYS",
        _whole(os.getenv("MAIL_OUTBOX_KEEP_DAYS"), DEFAULT_KEEP_DAYS),
    )
