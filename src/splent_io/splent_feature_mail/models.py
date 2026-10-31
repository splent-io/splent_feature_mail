"""The outbox: every mail MailService accepted, and what happened to it.

A row is written before anything is sent, so a mail that cannot go is
never lost without a trace: it waits for another attempt, or is marked
failed with the reason, for an administrator to see (/admin/mail).

No row ever holds a link that carries a token. A mail whose body has a
link, unless its sender said the links are harmless, is kept with every
link cut to its site and marked not retryable: it is sent once, at once,
by the process that holds it whole, and never again from here, because
sending it again would mean keeping the token. Whoever waits for such a
link asks for a new one (a reset form, a confirmation page), which mints a
new token. See services.MailService.send.

A mail may also be held: kept whole and not sent until its batch, the tag
it was held under, is released (``splent feature:mail release --tag
<tag>``). Nothing sends a held mail before that, the sweep included.
"""

from datetime import datetime, timezone

from sqlalchemy.dialects import mysql

from splent_framework.db import db

#: Waiting for an attempt, the first one or a retry.
QUEUED = "queued"
#: An attempt is under way. One that stays here past outbox.STUCK_AFTER
#: died with its process, and the sweep (feature:mail retry) takes it back.
SENDING = "sending"
#: The server took it.
SENT = "sent"
#: Nothing more will be tried: its attempts ran out, the server refused it
#: for good, or it carried a link and its one attempt failed.
FAILED = "failed"
#: Kept, and not sent until the batch it was held under (hold_tag) is
#: released: then it is queued as any other.
HELD = "held"

STATES = (HELD, QUEUED, SENDING, SENT, FAILED)

#: The longest tag a batch of held mails is named by.
HOLD_TAG_LENGTH = 64

# A body is text the size of a page, and an HTML one with its styles can
# pass the 64 KB of a MariaDB TEXT.
BodyType = db.Text().with_variant(mysql.MEDIUMTEXT(), "mysql", "mariadb")


def utcnow() -> datetime:
    """Now, in UTC, without the zone, the way every DateTime column here
    stores it."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class MailOutbox(db.Model):
    """One mail, from the moment MailService accepted it.

    ``recipients`` is the To header as sent. ``body_text`` and
    ``body_html`` are the two parts, with their links cut to the site when
    ``retryable`` is False (see the module docstring), or a line saying the
    body was withheld when the sender called it secret. ``attempts`` counts
    the tries of the current round, which an administrator's "Send again"
    starts anew, and ``last_error`` is the last one's reason, without a
    traceback. ``hold_tag`` names the batch a held mail waits with, and
    stays once it is released, saying which batch it came in.
    """

    # Kept by the feature itself: not in the admin panel's generic screens.
    __admin_internal__ = True

    __tablename__ = "mail_outbox"
    __table_args__ = (
        db.Index("ix_mail_outbox_state_created", "state", "created_at"),
        db.Index("ix_mail_outbox_created", "created_at"),
    )

    # SQLite only numbers an INTEGER primary key by itself, hence the
    # variant for the unit tests.
    id = db.Column(db.BigInteger().with_variant(db.Integer, "sqlite"), primary_key=True)
    recipients = db.Column(db.Text, nullable=False)
    sender = db.Column(db.String(320), nullable=False)
    reply_to = db.Column(db.String(320), nullable=True)
    subject = db.Column(db.String(998), nullable=False)
    body_text = db.Column(BodyType, nullable=False)
    body_html = db.Column(BodyType, nullable=True)
    retryable = db.Column(
        db.Boolean, nullable=False, default=True, server_default=db.true()
    )
    state = db.Column(
        db.String(16), nullable=False, default=QUEUED, server_default=QUEUED
    )
    attempts = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    last_error = db.Column(db.String(500), nullable=True)
    hold_tag = db.Column(db.String(HOLD_TAG_LENGTH), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    last_attempt_at = db.Column(db.DateTime, nullable=True)
    sent_at = db.Column(db.DateTime, nullable=True)

    def __repr__(self):
        return f"<MailOutbox {self.id} {self.state}>"
