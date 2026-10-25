"""mail0001_outbox and mail0002_held against the test database, down and
up again."""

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
HELD = _load("mail0002_held.py")


def _run(step, migration=MIGRATION):
    db.session.remove()
    with db.engine.connect() as connection:
        with Operations.context(MigrationContext.configure(connection)):
            getattr(migration, step)()
        connection.commit()


def _tables():
    return set(sa.inspect(db.engine).get_table_names())


def test_the_outbox_comes_and_goes(test_app):
    assert len(MIGRATION.revision) <= 32
    assert MIGRATION.down_revision is None
    with test_app.app_context():
        _reset_db()
        try:
            _run("downgrade", HELD)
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


def _columns():
    return {c["name"] for c in sa.inspect(db.engine).get_columns("mail_outbox")}


def test_a_held_mail_is_failed_by_the_downgrade(test_app):
    """mail 1.5.0 knows no held mail and would keep it for ever unsent: the
    downgrade fails it, saying which batch it waited with, so an
    administrator sends it again or discards it."""
    assert HELD.down_revision == MIGRATION.revision
    with test_app.app_context():
        _reset_db()
        try:
            _run("downgrade", HELD)
            assert "hold_tag" not in _columns()

            _run("upgrade", HELD)
            assert "hold_tag" in _columns()
            with db.engine.begin() as connection:
                for state, tag in (("held", "rb2"), ("queued", None)):
                    connection.execute(
                        sa.text(
                            "INSERT INTO mail_outbox (recipients, sender, subject, "
                            "body_text, state, hold_tag, created_at) VALUES "
                            "('a@x.org', 'hub@x.org', 'Hi', 'Hello', :state, :tag, "
                            "NOW())"
                        ),
                        {"state": state, "tag": tag},
                    )

            _run("downgrade", HELD)
            with db.engine.connect() as connection:
                rows = connection.execute(
                    sa.text("SELECT state, last_error FROM mail_outbox ORDER BY id")
                ).all()
            assert "hold_tag" not in _columns()
            assert rows[0][0] == "failed" and "Held under rb2" in rows[0][1]
            assert tuple(rows[1]) == ("queued", None)

            _run("upgrade", HELD)
            assert "hold_tag" in _columns()
        finally:
            _reset_db()
