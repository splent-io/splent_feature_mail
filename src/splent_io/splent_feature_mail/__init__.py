from flask_babel import lazy_gettext as _l
from splent_framework.blueprints.base_blueprint import create_blueprint
from splent_framework.services.service_locator import register_service

from splent_io.splent_feature_mail.services import MailService

mail_bp = create_blueprint(__name__)


def init_feature(app):
    from splent_framework.settings.settings_schema import register_settings

    from splent_io.splent_feature_mail.transport import check_settings

    # The framework has typed every MAIL_* key from the schema by now; what
    # no product means together (TLS and SSL, an unchecked certificate
    # outside development, a password in clear in production) stops the
    # start here.
    check_settings(app)
    register_service(app, "MailService", MailService)
    # Admin-editable sender address (declared once; the framework renders the
    # panel and persists the value). Blank falls back to the MAIL_FROM config.
    register_settings(
        "mail",
        "Email",
        [
            {
                "key": "mail_from",
                "type": "text",
                "default": "",
                "label": "Sender (From)",
                "help": "From address for outgoing email; blank uses MAIL_FROM.",
            }
        ],
        icon="mail",
    )
    _register_menu()


def _register_menu():
    """The outbox's screen, in the Administration section.

    No roles: the entry takes the ones role_required asks for on the page,
    so only administrators see it. Its badge counts the mails that failed,
    asked only for an account that sees the entry.
    """
    from splent_framework.nav.menu_registry import register_menu_item

    register_menu_item(
        "mail_outbox",
        _l("Mail"),
        endpoint="mail.admin_outbox",
        icon="mail",
        section="admin",
        order=90,
        badge=_failed_badge,
        match="mail.admin_",
    )


def _failed_badge():
    """How many mails failed, or nothing when the outbox cannot say (a
    database the migration has not reached)."""
    from sqlalchemy.exc import SQLAlchemyError

    from splent_io.splent_feature_mail.models import FAILED
    from splent_io.splent_feature_mail.outbox import counts

    try:
        return counts()[FAILED] or None
    except SQLAlchemyError:
        return None


def inject_context_vars(app):
    return {}
