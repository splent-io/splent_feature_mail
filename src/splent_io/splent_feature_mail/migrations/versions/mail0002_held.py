"""Mails held until their batch is released

A mail can wait in the outbox, whole, until whoever held it says it can
go: state ``held``, which nothing sends, the sweep included, and
``hold_tag``, the batch it waits with, which ``splent feature:mail
release --tag <tag>`` queues. A migration holds the notices a rollback
would make false until it can no longer be rolled back. The tag stays
once a mail is released, saying which batch it came in.

Every mail there is queued, sent or failed, so there is nothing to carry
over.

THE DOWNGRADE turns every mail still held into a failed one, with the
batch it waited with as its error: mail 1.5.0 knows no held mail, and
would keep it for ever, unsent and out of sight. Failed, an administrator
sees it on /admin/mail and sends it again, or discards it.

Revision ID: mail0002_held
Revises: mail0001_outbox
"""

import sqlalchemy as sa
from alembic import op

revision = "mail0002_held"
down_revision = "mail0001_outbox"
branch_labels = None
depends_on = None

TABLE = "mail_outbox"


def upgrade():
    op.add_column(TABLE, sa.Column("hold_tag", sa.String(64), nullable=True))


def downgrade():
    op.get_bind().execute(
        sa.text(
            f"UPDATE {TABLE} SET state = 'failed', "
            "last_error = CONCAT('Held under ', hold_tag, ' and never released: "
            "the downgrade of mail0002_held gave up on it.') "
            "WHERE state = 'held'"
        )
    )
    op.drop_column(TABLE, "hold_tag")
