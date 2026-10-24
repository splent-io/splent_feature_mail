"""The outbox: every mail MailService accepts, and what happened to it.

``mail_outbox`` keeps the mail (its links cut to their site when one may
carry a token, see models.py), its state (queued, sending, sent, failed),
the attempts of its current round, the last error, and when it was
created, last tried and sent.

Mail was sent at once and forgotten before this, so there is nothing to
carry over. Until the table exists, MailService sends at once as it did,
and says so in the log.

THE DOWNGRADE drops the table, with every mail waiting in it: those are
never sent.

Revision ID: mail0001_outbox
Revises:
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "mail0001_outbox"
down_revision = None
branch_labels = None
depends_on = None

TABLE = "mail_outbox"

BODY_TYPE = sa.Text().with_variant(mysql.MEDIUMTEXT(), "mysql", "mariadb")


def upgrade():
    op.create_table(
        TABLE,
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            primary_key=True,
            autoincrement=True,
        ),
        sa.Column("recipients", sa.Text(), nullable=False),
        sa.Column("sender", sa.String(320), nullable=False),
        sa.Column("reply_to", sa.String(320), nullable=True),
        sa.Column("subject", sa.String(998), nullable=False),
        sa.Column("body_text", BODY_TYPE, nullable=False),
        sa.Column("body_html", BODY_TYPE, nullable=True),
        sa.Column("retryable", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("state", sa.String(16), nullable=False, server_default="queued"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("last_attempt_at", sa.DateTime(), nullable=True),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
    )
    op.create_index(
        "ix_mail_outbox_state_created", TABLE, ["state", "created_at"], unique=False
    )
    op.create_index("ix_mail_outbox_created", TABLE, ["created_at"], unique=False)


def downgrade():
    op.drop_index("ix_mail_outbox_created", TABLE)
    op.drop_index("ix_mail_outbox_state_created", TABLE)
    op.drop_table(TABLE)
