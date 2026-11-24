"""[tool.splent.config_schema] declares and types every MAIL_* setting.

The schema is what product:validate checks a product's value against and
what the framework resolves at boot, so a port that is not a number or a
password in a committed file stops the start, naming the key, instead of
mail failing later without a word.
"""

import tomllib
from pathlib import Path

import pytest
from flask import Flask

from splent_io.splent_feature_mail.config import inject_config

schema = pytest.importorskip("splent_framework.params.schema")
runtime = pytest.importorskip("splent_framework.params.runtime")

PYPROJECT = Path(__file__).resolve().parents[5] / "pyproject.toml"


@pytest.fixture
def data():
    if not PYPROJECT.is_file():
        pytest.skip("an installed package ships no pyproject.toml")
    with open(PYPROJECT, "rb") as handle:
        return tomllib.load(handle)


@pytest.fixture
def declared(data):
    return schema.read_pyproject("splent_feature_mail", data)


def test_the_schema_can_be_used(declared):
    assert declared.errors == []


def test_every_setting_is_declared(declared, data):
    assert set(declared.params) == set(data["tool"]["splent"]["config"])


def test_the_deployment_decides_how_mail_goes_the_product_how_it_looks(declared):
    """The server, its account and the outbox are the deployment's; how a
    mail looks is the product's, and travels with its image."""
    binds = {name: p.bind for name, p in declared.params.items()}
    assert binds.pop("MAIL_LAYOUT") == "derivation"
    assert set(binds.values()) == {"deploy"}


def test_the_framework_resolves_the_defaults(declared, monkeypatch):
    """config.py reads nothing: every key reaches app.config through the
    framework, typed."""
    for key in declared.params:
        monkeypatch.delenv(key, raising=False)
    app = Flask(__name__)
    registry = runtime.ParamRegistry()
    registry.add(declared)
    app.extensions[runtime.PARAMS_KEY] = registry

    inject_config(app)
    runtime.resolve_feature(app, "splent_io.splent_feature_mail")

    for key, param in declared.params.items():
        assert param.default == app.config[key], key


def test_the_password_is_a_secret(declared):
    param = declared.params["MAIL_PASSWORD"]
    assert param.secret
    assert param.default == ""


@pytest.mark.parametrize("value", ["0", "65536", "smtp"])
def test_a_port_that_is_none_is_refused(declared, value):
    with pytest.raises(schema.ParamError):
        declared.params["MAIL_PORT"].convert(value)


@pytest.mark.parametrize("key", ["MAIL_USE_TLS", "MAIL_USE_SSL", "MAIL_TLS_VERIFY"])
@pytest.mark.parametrize("value, typed", [("true", True), ("0", False), ("off", False)])
def test_the_switches_read_every_spelling(declared, key, value, typed):
    assert declared.params[key].convert(value) is typed


def test_a_sender_without_an_address_is_refused(declared):
    param = declared.params["MAIL_FROM"]
    assert param.convert("Hub <no-reply@hub.example.org>")
    with pytest.raises(schema.ParamError):
        param.convert("no-reply")
