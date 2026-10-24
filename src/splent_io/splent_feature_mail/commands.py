"""
CLI commands contributed by splent_feature_mail.

These commands are auto-discovered by the framework and exposed in the
SPLENT CLI under the ``feature:mail`` group.

Usage::

    splent feature:mail test someone@example.com
    splent feature:mail retry
    splent feature:mail purge

They run inside the active product's Flask app context, so they reach the
product's settings and database directly.
"""

import click
from flask import current_app

from splent_io.splent_feature_mail import outbox, transport
from splent_io.splent_feature_mail.models import FAILED

TEST_SUBJECT = "SPLENT mail test"
TEST_BODY = (
    "This is a test mail, sent with splent feature:mail test.\n\n"
    "If it reached you, the site's mail settings work: the server took it "
    "and delivered it here."
)


@click.command("test")
@click.argument("email")
def test(email):
    """Send a test mail to EMAIL now, and say what the server answered.

    It goes through the outbox like any other mail, with a text and an HTML
    part, and is tried once, here, whatever TASKS_MODE says, so the answer
    is the server's. A failure is on the outbox's screen too.
    """
    from splent_io.splent_feature_mail.services import MailService, html_from_text

    service = MailService()
    click.echo(f"  Sending to {email} through {transport.describe_settings()}")
    click.echo(f"  From {service.from_address()}")
    message = outbox.Message(
        sender=service.from_address(),
        recipients=(email,),
        subject=TEST_SUBJECT,
        text=TEST_BODY,
        html=html_from_text(TEST_BODY),
    )
    mail_id = outbox.record(message, retryable=True)
    if mail_id is None:
        raise click.ClickException(
            "The outbox could not be written. Run splent db:upgrade, then try again."
        )
    if outbox.attempt(mail_id, message, last=True) == outbox.SENT:
        click.secho(f"  Sent (mail {mail_id}). Check the inbox of {email}.", fg="green")
        return
    row = outbox.find(mail_id)
    raise click.ClickException(f"Not sent (mail {mail_id}): {row.last_error}")


@click.command("retry")
@click.option(
    "--failed",
    is_flag=True,
    help="Also give every failed mail that can be sent again a new round.",
)
def retry(failed):
    """Send the mails still waiting whose retries were lost.

    In thread mode a retry waits in the web process, and a restart loses
    it. This sends every mail queued and idle for 20 minutes, or stuck in
    an attempt for 10, one attempt each, here, whatever TASKS_MODE says.
    Run it on a schedule, every 15 minutes. --failed also gives the failed
    mails that can be sent again a new round, once the reason is fixed.
    """
    renewed = outbox.requeue_failed() if failed else []
    due = list(dict.fromkeys([*renewed, *outbox.due()]))
    if not due:
        click.echo("  Nothing waits.")
        return
    results = {}
    for mail_id in due:
        outcome = outbox.attempt(mail_id)
        results[outcome] = results.get(outcome, 0) + 1
    sent = results.get(outbox.SENT, 0)
    click.secho(
        f"  {sent} sent, {results.get(outbox.RETRY, 0)} waiting for another "
        f"attempt, {results.get(FAILED, 0)} failed.",
        fg="green" if sent == len(due) else "yellow",
    )


@click.command("purge")
def purge():
    """Delete the mails sent or given up on long ago.

    Long ago is more than MAIL_OUTBOX_KEEP_DAYS (30) days. The ones still on
    their way stay. Run it once a day.
    """
    days = int(current_app.config.get("MAIL_OUTBOX_KEEP_DAYS") or 30)
    removed = outbox.purge(days)
    click.secho(f"  Removed {removed} mail(s) older than {days} days.", fg="green")


cli_commands = [test, retry, purge]
