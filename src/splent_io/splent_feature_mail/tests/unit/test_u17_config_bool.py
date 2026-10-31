"""MAIL_USE_TLS accepts the boolean spellings every SPLENT feature accepts.

product:env writes a TOML boolean as "true" or "false", so reading only "1"
turned TLS off for MAIL_USE_TLS = true. The framework resolves the value.
"""

import tomllib
from pathlib import Path

import pytest
from flask import Flask

from splent_io.splent_feature_mail.config import inject_config

schema = pytest.importorskip("splent_framework.params.schema")
runtime = pytest.importorskip("splent_framework.params.runtime")

PYPROJECT = Path(__file__).resolve().parents[5] / "pyproject.toml"


def _tls(monkeypatch, value):
    if not PYPROJECT.is_file():
        pytest.skip("an installed package ships no pyproject.toml")
    if value is None:
        monkeypatch.delenv("MAIL_USE_TLS", raising=False)
    else:
        monkeypatch.setenv("MAIL_USE_TLS", value)
    with open(PYPROJECT, "rb") as handle:
        declared = schema.read_pyproject("splent_feature_mail", tomllib.load(handle))
    app = Flask(__name__)
    registry = runtime.ParamRegistry()
    registry.add(declared)
    app.extensions[runtime.PARAMS_KEY] = registry
    inject_config(app)
    runtime.resolve_feature(app, "splent_io.splent_feature_mail")
    return app.config["MAIL_USE_TLS"]


@pytest.mark.parametrize("value", ["1", "true", "True", " TRUE ", "yes", "on"])
def test_mail_use_tls_accepts_true(monkeypatch, value):
    assert _tls(monkeypatch, value) is True


@pytest.mark.parametrize("value", [None, "", "0", "false", "no", "off"])
def test_mail_use_tls_false_values(monkeypatch, value):
    assert _tls(monkeypatch, value) is False
