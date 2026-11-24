"""Email sending service (SMTP, stdlib only).

Registered under the generic ``MailService`` name so any feature can send
transactional email without caring about the transport. Built on stdlib
``smtplib`` + ``email.message.EmailMessage``, no third-party dependency.

Every mail goes through the outbox (models.MailOutbox), which records its
state, its attempts and the last error, and an administrator sees the ones
that failed on /admin/mail. A mail whose links carry nothing secret is
sent in the background by the framework's task runner, with retries
(tasks.deliver). One that may carry a token in a link is kept with its
links cut and sent once, at once, as before: see send().

SMTP transport is read from the product's config/.env (MAIL_HOST,
MAIL_PORT, MAIL_USE_TLS, MAIL_USE_SSL, MAIL_TLS_VERIFY, MAIL_USERNAME,
MAIL_PASSWORD, MAIL_TIMEOUT), see config.py and transport.py. The From
address is read from the admin-editable SettingsService first (key
``mail_from``, so it can be changed at runtime from the admin panel),
falling back to MAIL_FROM.

Defaults target MailHog in development (localhost:1025, no TLS/auth).
"""

import html as html_lib
import logging
import re
from urllib.parse import urlsplit

from flask import current_app

from splent_framework.services.service_locator import service_proxy
from splent_io.splent_feature_mail import layout, outbox, transport

logger = logging.getLogger(__name__)

# Kept for the code that imported it: MAIL_TIMEOUT is what applies now.
SMTP_TIMEOUT = transport.DEFAULT_TIMEOUT

# A link, as it appears in a text part or in an HTML one (an href, or the
# address written out). What closes a sentence is not part of it.
_LINK = layout.LINK
_TRAILING = layout.TRAILING

#: What a link becomes in a mail kept without its tokens.
LINK_REMOVED = "[link removed]"
#: The body kept for a mail its sender called secret.
WITHHELD = "(Not kept: the sender said this mail carries a secret.)"


def links(text: str | None, *, html: bool = False) -> set[str]:
    """The links in ``text``, a text part, or an HTML one (``html``), whose
    entities are read first so ``&amp;`` in an href is the ``&`` of the
    text."""
    if html:
        text = html_lib.unescape(text or "")
    found = set()
    for match in _LINK.findall(text or ""):
        link = match.rstrip(_TRAILING)
        if link:
            found.add(link)
    return found


def cut_links(text: str | None) -> str | None:
    """``text`` with every link cut to its site, ``https://example.org/[link
    removed]``: what is left says where the link went, never what opened
    it."""
    if text is None:
        return None

    def cut(match):
        parts = urlsplit(match.group(0))
        return f"{parts.scheme}://{parts.netloc}/{LINK_REMOVED}"

    return _LINK.sub(cut, text)


def html_from_text(text: str) -> str:
    """An HTML part saying what ``text`` says: escaped, its paragraphs kept,
    its links made links. A caller that has no HTML template yet passes it
    as ``html``, and every link is in both parts by construction."""
    paragraphs = []
    for block in re.split(r"\n\s*\n", (text or "").strip()):
        paragraphs.append(
            "<p>" + layout.linkify(block).replace("\n", "<br>\n") + "</p>"
        )
    return (
        '<!doctype html>\n<html><body style="font-family: sans-serif; '
        'line-height: 1.5">\n' + "\n".join(paragraphs) + "\n</body></html>\n"
    )


class MailService:
    """Send transactional email over SMTP, through the outbox."""

    def _setting(self, key, default=None):
        """Read an admin-editable setting, tolerating an absent SettingsService."""
        try:
            return service_proxy("SettingsService").get(key, default)
        except Exception:
            return default

    def from_address(self):
        """The From address: admin setting first, then MAIL_FROM config."""
        configured = self._setting("mail_from", None)
        if configured:
            return configured
        return current_app.config["MAIL_FROM"]

    # Also on the service, for a caller that holds only
    # service_proxy("MailService").
    html_from_text = staticmethod(html_from_text)

    def send(
        self, to, subject, body, reply_to=None, *, html=None, sensitive=None, hold=None
    ):
        """Send an email with a plain-text body and, optionally, an HTML one.
        Returns True when the mail went or is on its way, False when it
        could not go.

        Raises nothing for transport errors: they are logged, recorded in
        the outbox, and an administrator sees them on /admin/mail. Raises
        ValueError for a mail no server could take (a header with a line
        break) and for an HTML part whose links are not the text's.

        Args:
            to: recipient address (or list of addresses).
            subject: subject line.
            body: plain-text message body.
            reply_to: optional Reply-To address.
            html: optional HTML part. It carries the same links as ``body``,
                so a reader whose mail client shows only one of the parts
                can follow every link; see html_from_text. Without one, a
                product with MAIL_LAYOUT ``branded`` gets one built from
                ``body`` in its colours (layout.py); the text is the same.
            sensitive: whether a link in the mail carries a secret (a token
                that opens something). None, the default, takes any link to
                carry one, False says none does, and True withholds the
                whole body, links or not.
            hold: the tag of a batch to hold the mail with: it is kept,
                whole, and sent once the batch is released (``splent
                feature:mail release --tag <hold>``), never before. Only a
                mail whose links carry no secret can wait, since it is sent
                from the outbox; ValueError for any other, and for a tag
                that is not 1 to 64 letters, digits, ".", "_" or "-".

        What is kept, and how it goes, follows from ``sensitive``:

        - A mail without a link, or with ``sensitive=False``, is kept whole
          and sent in the background by the task runner, retried for about
          half an hour when the server cannot take it. True means it is in
          the outbox and on its way.
        - Any other is kept with its links cut to their site (or, with
          ``sensitive=True``, without its body) and marked not retryable.
          It is sent at once, by this process, once, as send() always did,
          and the answer is whether the server took it. Retrying it would
          mean keeping the token; whoever waits for the link asks for a new
          one, which the reset and confirmation pages offer.

        A database the outbox migration has not reached yet keeps nothing:
        the mail is sent at once, as before, and the log says so. A mail to
        be held is not sent then: False, and the log says so.
        """
        recipients = tuple([to] if isinstance(to, str) else list(to or ()))
        recipients = tuple(r for r in recipients if r)
        if not recipients:
            logger.warning("MailService: a mail with no recipient was not sent")
            return False
        if html is not None:
            _same_links(body, html)
        elif layout.enabled():
            html = _branded(subject, body)

        message = outbox.Message(
            sender=self.from_address(),
            recipients=recipients,
            subject=subject,
            text=body,
            html=html,
            reply_to=reply_to,
        )
        # Built here, so a header no server could take refuses the call
        # before anything is kept.
        message.as_email()

        secret = sensitive is True or (
            sensitive is None and bool(links(body) or links(html, html=True))
        )
        if hold is not None:
            return self._hold(message, outbox.check_tag(hold), secret)
        if not secret:
            mail_id = outbox.record(message, retryable=True)
            if mail_id is None:
                return self._send_now(message)
            return queue(mail_id)

        if sensitive is True:
            kept = outbox.Message(
                message.sender, recipients, subject, WITHHELD, None, reply_to
            )
        else:
            kept = outbox.Message(
                message.sender,
                recipients,
                subject,
                cut_links(body),
                cut_links(html),
                reply_to,
            )
        mail_id = outbox.record(kept, retryable=False)
        if mail_id is None:
            return self._send_now(message)
        return outbox.attempt(mail_id, message) == outbox.SENT

    def _hold(self, message, tag: str, secret: bool) -> bool:
        """Keep ``message`` whole under ``tag``, for its release."""
        if secret:
            raise ValueError(
                "A held mail is sent from the outbox, which keeps no link that "
                "may carry a token: pass sensitive=False if none does."
            )
        if outbox.record(message, retryable=True, hold=tag) is None:
            logger.warning(
                "mail: a mail to %s held as %s was not kept; run db:upgrade",
                ", ".join(message.recipients),
                tag,
            )
            return False
        return True

    def _send_now(self, message) -> bool:
        """Send without the outbox, the way send() did before it."""
        logger.warning(
            "mail: sending to %s without a record; run db:upgrade so the outbox exists",
            ", ".join(message.recipients),
        )
        try:
            transport.deliver(message.as_email())
            return True
        except Exception as e:
            current_app.logger.warning(
                "MailService failed to send to %s via %s:%s — %s",
                list(message.recipients),
                current_app.config.get("MAIL_HOST"),
                current_app.config.get("MAIL_PORT"),
                e,
            )
            return False


def queue(mail_id: int) -> bool:
    """Hand outbox row ``mail_id`` to the task runner (tasks.deliver). When
    the runner cannot take it (TASKS_MODE=rq and Redis down), one attempt
    is made here, and the sweep sends it later if that one fails too."""
    from splent_framework.tasks import enqueue

    from splent_io.splent_feature_mail.tasks import deliver

    try:
        enqueue(deliver, {"mail_id": mail_id}, key=mail_id, after_commit=False)
    except Exception:
        logger.exception(
            "mail: the task runner did not take mail %s; sending it now", mail_id
        )
        outbox.attempt(mail_id)
    return True


def _branded(subject: str, body: str) -> str | None:
    """The branded HTML part for ``body``, or None (the text goes alone)
    when it cannot be built or would not carry the text's links: the
    layout never stops a mail its sender wrote right."""
    try:
        built = layout.render(subject, body)
        _same_links(body, built)
        return built
    except Exception:
        logger.exception(
            "mail: the branded HTML part was left out; the text goes alone"
        )
        return None


def _same_links(text: str, html: str) -> None:
    """Refuse an HTML part whose links are not the text part's. The message
    counts them and never quotes one, since a link may carry a token and
    the error may reach a log."""
    in_text, in_html = links(text), links(html, html=True)
    if in_text == in_html:
        return
    raise ValueError(
        "The text and HTML parts of a mail must carry the same links: "
        f"{len(in_text - in_html)} only in the text, "
        f"{len(in_html - in_text)} only in the HTML."
    )


def sender():
    """Convenience accessor for the registered MailService instance."""
    return service_proxy("MailService")
