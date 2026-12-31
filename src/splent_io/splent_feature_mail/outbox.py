"""Writing and reading the outbox, and one attempt at sending a row.

Every write goes through a connection of its own and is committed at once,
never through the caller's session. A mail MailService accepts is recorded
whatever the caller's transaction does next, as it was sent whatever it
did when send() talked to the server itself, and the outbox never commits
what the caller left pending.

An attempt claims its row first (queued to sending, in one UPDATE that
only one attempt can win), so two attempts at once, a retry and the sweep
or an administrator's "Send again", never both send it. A process that
dies between the server taking the mail and the row saying so leaves it in
sending; the sweep takes it back after STUCK_AFTER, and it may then arrive
twice. Mail is delivered at least once.

How many attempts and how far apart (MAX_ATTEMPTS, BACKOFF) is the task's
(tasks.deliver), which waits 1, 2, 4, 8 and 16 minutes between them. Its
retries live in the web process in thread mode, so a restart loses them;
the sweep (``splent feature:mail retry``, on a schedule) sends what has
waited longer than SWEEP_AFTER.

A held mail is none of the sweep's: it waits, whole, until ``release``
queues its batch, the rows held under one tag.
"""

import logging
import re
from dataclasses import dataclass
from datetime import timedelta
from email.message import EmailMessage
from email.utils import formataddr, getaddresses

from sqlalchemy.exc import SQLAlchemyError

from splent_framework.db import db
from splent_framework.tasks.runs import describe
from splent_io.splent_feature_mail import transport
from splent_io.splent_feature_mail.models import (
    FAILED,
    HELD,
    HOLD_TAG_LENGTH,
    QUEUED,
    SENDING,
    SENT,
    MailOutbox,
    utcnow,
)
from splent_io.splent_feature_mail.repositories import (
    OutboxRepository,
    OutboxScreenRepository,
)

logger = logging.getLogger(__name__)

#: Tries per round: the first and five retries.
MAX_ATTEMPTS = 6
#: Seconds before the first retry, doubled for each one after.
BACKOFF = 60
#: A queued mail idle this long lost its retries (a restart in thread mode).
#: Longer than the longest wait between two retries.
SWEEP_AFTER = timedelta(minutes=20)
#: An attempt that has not settled in this long died with its process.
STUCK_AFTER = timedelta(minutes=10)

#: What one attempt came to.
SKIPPED = "skipped"  # not queued: sent, failed or being sent meanwhile
RETRY = "retry"  # failed, and another attempt may follow

#: What a batch of held mails may be called: letters, digits, ".", "_" and
#: "-", so it is typed on a command line as it was written.
HOLD_TAG = re.compile(rf"[A-Za-z0-9._-]{{1,{HOLD_TAG_LENGTH}}}")

_screen = OutboxScreenRepository()


def check_tag(tag: str) -> str:
    """``tag`` if it can name a batch of held mails; ValueError otherwise."""
    if not isinstance(tag, str) or not HOLD_TAG.fullmatch(tag):
        raise ValueError(
            "A batch of held mails is named by 1 to "
            f"{HOLD_TAG_LENGTH} letters, digits, '.', '_' or '-'."
        )
    return tag


@dataclass(frozen=True)
class Message:
    """A mail as MailService was asked to send it."""

    sender: str
    recipients: tuple
    subject: str
    text: str
    html: str | None = None
    reply_to: str | None = None

    def as_email(self) -> EmailMessage:
        """The message smtplib sends: plain text, and the HTML part as its
        alternative when there is one."""
        msg = EmailMessage()
        msg["From"] = self.sender
        msg["To"] = ", ".join(self.recipients)
        msg["Subject"] = self.subject
        if self.reply_to:
            msg["Reply-To"] = self.reply_to
        msg.set_content(self.text)
        if self.html is not None:
            msg.add_alternative(self.html, subtype="html")
        return msg


def _message_of(row) -> Message:
    # The To header as it was sent, read back the way a mail reader reads
    # it, so a name with a comma in it stays one recipient.
    recipients = tuple(
        formataddr(pair) for pair in getaddresses([row.recipients]) if pair[1]
    )
    return Message(
        sender=row.sender,
        recipients=recipients,
        subject=row.subject,
        text=row.body_text,
        html=row.body_html,
        reply_to=row.reply_to,
    )


def record(stored: Message, *, retryable: bool, hold: str | None = None) -> int | None:
    """Write ``stored`` to the outbox, queued, or held under the tag
    ``hold``, and return its id. None when the outbox cannot be written (a
    database the migration has not reached yet), which the caller answers
    by sending at once, as before, unless it was to be held."""
    try:
        with db.engine.begin() as connection:
            return OutboxRepository(connection).add(
                recipients=", ".join(stored.recipients),
                sender=stored.sender,
                reply_to=stored.reply_to,
                subject=stored.subject,
                body_text=stored.text,
                body_html=stored.html,
                retryable=retryable,
                state=QUEUED if hold is None else HELD,
                hold_tag=hold,
                attempts=0,
                created_at=utcnow(),
            )
    except SQLAlchemyError:
        logger.exception("mail: the outbox could not be written")
        return None


def latest_failed(limit: int) -> list[MailOutbox]:
    """The mails that failed, for the screen, newest first."""
    return _screen.failed(limit)


def latest_waiting(limit: int) -> list[MailOutbox]:
    """The mails waiting for another attempt, for the screen, newest first."""
    return _screen.waiting_to_retry(limit)


def get_or_404(mail_id: int) -> MailOutbox:
    return _screen.get_or_404(mail_id)


def find(mail_id: int):
    """The row ``mail_id`` as it stands now, or None. Read on a connection of
    its own: a session that has read anything since the row was written
    still sees the database as it was then."""
    with db.engine.connect() as connection:
        return OutboxRepository(connection).find(mail_id)


def claim(mail_id: int):
    """Take ``mail_id`` from queued to sending and count the attempt. The
    row as it stands then, or None when it was not queued."""
    with db.engine.begin() as connection:
        return OutboxRepository(connection).claim(mail_id, utcnow())


def settle(mail_id: int, state: str, error: str | None = None) -> None:
    """Record how the attempt on ``mail_id`` ended."""
    values = {"state": state, "last_error": error}
    if state == SENT:
        values["sent_at"] = utcnow()
    with db.engine.begin() as connection:
        OutboxRepository(connection).change(mail_id, **values)


def attempt(mail_id: int, message: Message | None = None, *, last: bool = False) -> str:
    """One attempt at sending ``mail_id``: SENT, FAILED, RETRY or SKIPPED.

    ``message`` is the mail whole, for one whose row keeps it redacted;
    otherwise it is rebuilt from the row. A row that is not retryable, a
    refusal that is permanent (transport.permanent), the last of
    MAX_ATTEMPTS and ``last`` end in FAILED; any other failure goes back to
    queued, for the next attempt.
    """
    row = claim(mail_id)
    if row is None:
        return SKIPPED
    if message is None and not row.retryable:
        # Its body was never kept whole, and the process that held it is
        # gone (the sweep found it waiting).
        settle(mail_id, FAILED, "Not sent: it carried a link, which is not kept.")
        return FAILED
    try:
        transport.deliver((message or _message_of(row)).as_email())
    except Exception as error:
        give_up = (
            last
            or not row.retryable
            or row.attempts >= MAX_ATTEMPTS
            or transport.permanent(error)
        )
        settle(mail_id, FAILED if give_up else QUEUED, describe(error))
        logger.warning(
            "mail: attempt %s at mail %s to %s failed%s: %s",
            row.attempts,
            mail_id,
            row.recipients,
            "" if not give_up else ", giving up",
            describe(error),
        )
        return FAILED if give_up else RETRY
    settle(mail_id, SENT)
    return SENT


def due(now=None) -> list[int]:
    """The mails the sweep sends: queued and idle for SWEEP_AFTER, and those
    whose attempt has not settled in STUCK_AFTER, which go back to queued.
    Oldest first."""
    now = now or utcnow()
    with db.engine.begin() as connection:
        mails = OutboxRepository(connection)
        mails.take_back_stuck(now - STUCK_AFTER)
        return mails.idle_ids(now - SWEEP_AFTER)


def held() -> dict[str, int]:
    """How many mails each batch still holds, by tag."""
    with db.engine.connect() as connection:
        return OutboxRepository(connection).count_held_by_tag()


def release(tag: str) -> list[int]:
    """Queue every mail held under ``tag``, oldest first, and return their
    ids. Each is a mail like any other from then on: tried, retried and
    swept. A mail released twice is queued once: the second finds it held
    no more."""
    with db.engine.begin() as connection:
        mails = OutboxRepository(connection)
        ids = mails.lock_held_ids(tag)
        if ids:
            mails.queue_held(ids)
    return ids


def requeue(mail_id: int) -> bool:
    """A new round for a failed mail that can be sent again: queued, with
    its attempts counted from nothing. False for any other."""
    with db.engine.begin() as connection:
        return OutboxRepository(connection).queue_failed(mail_id)


def requeue_failed() -> list[int]:
    """A new round for every failed mail that can be sent again."""
    with db.engine.begin() as connection:
        ids = OutboxRepository(connection).retryable_failed_ids()
    return [mail_id for mail_id in ids if requeue(mail_id)]


def discard(mail_id: int) -> bool:
    """Forget a mail that is not on its way (failed or sent)."""
    with db.engine.begin() as connection:
        return OutboxRepository(connection).delete_settled(mail_id)


def purge(keep_days: int, now=None) -> int:
    """Delete the mails sent or failed more than ``keep_days`` ago. The
    ones still on their way stay."""
    before = (now or utcnow()) - timedelta(days=keep_days)
    with db.engine.begin() as connection:
        return OutboxRepository(connection).delete_settled_before(before)


def counts() -> dict[str, int]:
    """How many mails are in each state."""
    found = {state: 0 for state in (HELD, QUEUED, SENDING, SENT, FAILED)}
    with db.engine.connect() as connection:
        found.update(OutboxRepository(connection).count_by_state())
    return found
