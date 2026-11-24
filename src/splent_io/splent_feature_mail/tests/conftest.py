from splent_framework.fixtures.fixtures import *  # noqa: F401,F403
import smtplib

import pytest


class FakeServer:
    """What a fake SMTP server was asked, and what it should answer.

    ``refusals`` are raised by send_message in order, one per attempt, so a
    test says how many attempts fail and how. ``connections`` holds every
    connection made, with the TLS context it was given.
    """

    def __init__(self):
        self.sent = []
        self.refusals = []
        self.connections = []

    def factory(self, ssl):
        server = self

        class Connection:
            def __init__(self, host, port, timeout=None, context=None):
                self.host, self.port, self.timeout = host, port, timeout
                self.ssl = ssl
                self.context = context
                self.starttls_context = None
                self.login_as = None
                server.connections.append(self)

            def starttls(self, context=None):
                self.starttls_context = context

            def login(self, username, password):
                self.login_as = username

            def send_message(self, message):
                if server.refusals:
                    raise server.refusals.pop(0)
                server.sent.append(message)

            def quit(self):
                pass

            def close(self):
                pass

        return Connection

    def bodies(self, index=-1):
        """The text and HTML parts of a message sent, as strings."""
        message = self.sent[index]
        text = message.get_body(preferencelist=("plain",))
        html = message.get_body(preferencelist=("html",))
        return (
            text.get_content() if text is not None else None,
            html.get_content() if html is not None else None,
        )


@pytest.fixture
def smtp(monkeypatch):
    """A fake SMTP server in place of smtplib's."""
    server = FakeServer()
    monkeypatch.setattr(smtplib, "SMTP", server.factory(ssl=False))
    monkeypatch.setattr(smtplib, "SMTP_SSL", server.factory(ssl=True))
    return server


@pytest.fixture
def mail_app(test_app, monkeypatch):
    """The product's app with a known transport: plain SMTP, no login, a
    sender of its own."""
    for key, value in {
        "MAIL_HOST": "smtp.example.org",
        "MAIL_PORT": 2525,
        "MAIL_USE_TLS": False,
        "MAIL_USE_SSL": False,
        "MAIL_TLS_VERIFY": True,
        "MAIL_USERNAME": "",
        "MAIL_PASSWORD": "",
        "MAIL_FROM": "hub@example.org",
        "MAIL_TIMEOUT": 10,
        # Text alone, whatever the product chose: the tests of the layout
        # turn it on themselves.
        "MAIL_LAYOUT": "",
    }.items():
        monkeypatch.setitem(test_app.config, key, value)
    return test_app
