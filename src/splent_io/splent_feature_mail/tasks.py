"""Sending an outbox row in the background, through the framework's task
runner (splent_framework.tasks).

TASKS_MODE decides where it runs: in a thread of the web process (the
default), in an RQ worker, or in the caller (sync, what the tests use).
Each attempt is one call of deliver; a failure that may pass raises, and
the runner tries again after 1, 2, 4, 8 and 16 minutes (outbox.BACKOFF,
doubled), so outbox.MAX_ATTEMPTS tries in all. The row counts them, and
gives up on the last one, on a refusal that is permanent and on a row that
is not retryable, which is why the runner's own count never decides.
"""

from splent_framework.tasks import task

from splent_io.splent_feature_mail import outbox

#: Seconds one attempt may take: connecting, the TLS handshake, the login
#: and the message, each bounded by MAIL_TIMEOUT.
ATTEMPT_TIMEOUT = 120


class MailNotSentYet(Exception):
    """The attempt failed and another one follows. Raised so the runner
    waits and tries again; the reason is in the row's last_error."""


@task(timeout=ATTEMPT_TIMEOUT, retries=outbox.MAX_ATTEMPTS - 1, backoff=outbox.BACKOFF)
def deliver(mail_id):
    """One attempt at sending outbox row ``mail_id``. Doing nothing when the
    row is not queued any more makes a second run harmless."""
    if outbox.attempt(int(mail_id)) == outbox.RETRY:
        raise MailNotSentYet(f"mail {mail_id} is tried again later")
