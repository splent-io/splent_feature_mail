"""The outbox's screen, for administrators: the mails that failed, the ones
waiting for another attempt, the batches held, and a way to send a failed
one again.

A mail kept without its links (it carried a token) cannot be sent again
from here: the screen says so, and whoever waited for it asks for a new
link.
"""

from flask import abort, current_app, flash, redirect, render_template, url_for
from flask_babel import gettext as _
from splent_framework.decorators.decorators import role_required

from splent_io.splent_feature_mail import mail_bp, outbox
from splent_io.splent_feature_mail.forms import OutboxActionForm
from splent_io.splent_feature_mail.services import queue
from splent_io.splent_feature_mail.models import (
    FAILED,
    QUEUED,
    SENDING,
    MailOutbox,
)

#: Who may see the outbox. Its rows hold addresses and the mails without a
#: link, so the same administrators as the accounts screen.
ADMIN_ROLES = ("admin",)

#: Rows each list shows, newest first.
SHOWN = 100


def _panel_url():
    return (
        url_for("admin.dashboard")
        if "admin.dashboard" in current_app.view_functions
        else None
    )


@mail_bp.route("/admin/mail", methods=["GET"])
@role_required(*ADMIN_ROLES)
def admin_outbox():
    failed = (
        MailOutbox.query.filter_by(state=FAILED)
        .order_by(MailOutbox.created_at.desc(), MailOutbox.id.desc())
        .limit(SHOWN)
        .all()
    )
    waiting = (
        MailOutbox.query.filter(
            MailOutbox.state.in_((QUEUED, SENDING)), MailOutbox.attempts > 0
        )
        .order_by(MailOutbox.created_at.desc(), MailOutbox.id.desc())
        .limit(SHOWN)
        .all()
    )
    return render_template(
        "mail/admin/outbox.html",
        failed=failed,
        waiting=waiting,
        counts=outbox.counts(),
        held=outbox.held(),
        max_attempts=outbox.MAX_ATTEMPTS,
        action_form=OutboxActionForm(),
        panel_url=_panel_url(),
    )


def _checked_form():
    form = OutboxActionForm()
    if not form.validate_on_submit():
        flash(_("The request could not be verified. Try again."), "danger")
        return None
    return form


@mail_bp.route("/admin/mail/<int:mail_id>/retry", methods=["POST"])
@role_required(*ADMIN_ROLES)
def admin_outbox_retry(mail_id):
    """A new round of attempts for a failed mail, in the background."""
    mail = MailOutbox.query.get(mail_id)
    if mail is None:
        abort(404)
    if _checked_form() is not None:
        if outbox.requeue(mail_id):
            queue(mail_id)
            flash(
                _("The mail to %(to)s is on its way again.", to=mail.recipients),
                "success",
            )
        elif not mail.retryable:
            flash(
                _(
                    "This mail carried a link, which is not kept, so it cannot "
                    "be sent again. Whoever waited for it asks for a new one."
                ),
                "warning",
            )
        else:
            flash(_("This mail is not one that failed any more."), "info")
    return redirect(url_for("mail.admin_outbox"))


@mail_bp.route("/admin/mail/<int:mail_id>/discard", methods=["POST"])
@role_required(*ADMIN_ROLES)
def admin_outbox_discard(mail_id):
    """Forget a failed mail."""
    mail = MailOutbox.query.get(mail_id)
    if mail is None:
        abort(404)
    if _checked_form() is not None:
        if outbox.discard(mail_id):
            flash(_("The mail to %(to)s was discarded.", to=mail.recipients), "success")
        else:
            flash(_("This mail is on its way, so it was not discarded."), "info")
    return redirect(url_for("mail.admin_outbox"))
