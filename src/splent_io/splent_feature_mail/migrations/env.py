"""Alembic migration environment for splent_feature_mail."""

from splent_io.splent_feature_mail import models  # noqa: F401
from splent_framework.migrations.feature_env import run_feature_migrations

FEATURE_NAME = "splent_feature_mail"
FEATURE_TABLES = {"mail_outbox"}

run_feature_migrations(FEATURE_NAME, FEATURE_TABLES)
