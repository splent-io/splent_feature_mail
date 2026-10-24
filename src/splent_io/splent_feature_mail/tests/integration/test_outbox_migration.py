"""mail0001_outbox against the test database, down and up again."""

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from splent_framework.db import db
from splent_framework.fixtures.fixtures import _reset_db

VERSIONS = Path(__file__).resolve().parents[2] / "migrations" / "versions"


def _load(filename):
    spec = importlib.util.spec_from_file_location(
        f"{filename[:-3]}_under_test", VERSIONS / filename
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MIGRATION = _load("mail0001_outbox.py")


def _run(step):
    db.session.remove()
    with db.engine.connect() as connection:
        with Operations.context(MigrationContext.configure(connection)):
            getattr(MIGRATION, step)()
        connection.commit()


def _tables():
    return set(sa.inspect(db.engine).get_table_names())


def test_the_outbox_comes_and_goes(test_app):
    assert len(MIGRATION.revision) <= 32
    assert MIGRATION.down_revision is None
    with test_app.app_context():
        _reset_db()
        try:
            _run("downgrade")
            assert "mail_outbox" not in _tables()

            _run("upgrade")
            assert "mail_outbox" in _tables()
            indexes = {
                i["name"] for i in sa.inspect(db.engine).get_indexes("mail_outbox")
            }
            assert {"ix_mail_outbox_state_created", "ix_mail_outbox_created"} <= indexes
            # A row as the model writes it, and the defaults the table gives.
            with db.engine.begin() as connection:
                connection.execute(
                    sa.text(
                        "INSERT INTO mail_outbox (recipients, sender, subject, "
                        "body_text, created_at) VALUES ('a@x.org', 'hub@x.org', "
                        "'Hi', 'Hello', NOW())"
                    )
                )
                row = connection.execute(
                    sa.text("SELECT state, attempts, retryable FROM mail_outbox")
                ).one()
            assert (row[0], row[1], bool(row[2])) == ("queued", 0, True)

            _run("downgrade")
            assert "mail_outbox" not in _tables()
        finally:
            _reset_db()
