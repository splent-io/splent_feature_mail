"""MAIL_USE_TLS accepts the boolean spellings every SPLENT feature accepts.

product:env writes a TOML boolean as "true" or "false", so reading only "1"
turned TLS off for MAIL_USE_TLS = true.
"""

import pytest
from flask import Flask

from splent_io.splent_feature_mail.config import inject_config


def _tls(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("MAIL_USE_TLS", raising=False)
    else:
        monkeypatch.setenv("MAIL_USE_TLS", value)
    app = Flask(__name__)
    inject_config(app)
    return app.config["MAIL_USE_TLS"]


@pytest.mark.parametrize("value", ["1", "true", "True", " TRUE ", "yes", "on"])
def test_mail_use_tls_accepts_true(monkeypatch, value):
    assert _tls(monkeypatch, value) is True


@pytest.mark.parametrize("value", [None, "", "0", "false", "no", "off"])
def test_mail_use_tls_false_values(monkeypatch, value):
    assert _tls(monkeypatch, value) is False
