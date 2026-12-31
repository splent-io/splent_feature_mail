"""The outbox's screen, for administrators: the mails that failed, the ones
waiting for another attempt, the batches held, and a way to send a failed
one again.

A mail kept without its links (it carried a token) cannot be sent again
from here: the screen says so, and whoever waited for it asks for a new
link.
"""

from flask import flash, redirect, render_template, url_for
from flask_babel import gettext as _
from splent_framework.decorators.decorators import role_required
from splent_framework.roles import ADMIN_ROLES
from splent_framework.urls import has_endpoint

from splent_io.splent_feature_mail import mail_bp, outbox
from splent_io.splent_feature_mail.forms import OutboxActionForm
from splent_io.splent_feature_mail.services import queue

#: Rows each list shows, newest first.
SHOWN = 100


def _panel_url():
    return url_for("admin.dashboard") if has_endpoint("admin.dashboard") else None


@mail_bp.route("/admin/mail", methods=["GET"])
@role_required(*ADMIN_ROLES)
def admin_outbox():
    return render_template(
        "mail/admin/outbox.html",
        failed=outbox.latest_failed(SHOWN),
        waiting=outbox.latest_waiting(SHOWN),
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
    mail = outbox.get_or_404(mail_id)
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
    mail = outbox.get_or_404(mail_id)
    if _checked_form() is not None:
        if outbox.discard(mail_id):
            flash(_("The mail to %(to)s was discarded.", to=mail.recipients), "success")
        else:
            flash(_("This mail is on its way, so it was not discarded."), "info")
    return redirect(url_for("mail.admin_outbox"))
