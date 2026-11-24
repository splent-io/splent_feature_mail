"""mail feature configuration.

The SMTP settings the MailService sends through. Defaults target MailHog
(host=localhost, port=1025, no TLS/auth) so development works out of the
box; set real values in the product's .env for production.

[tool.splent.config_schema] in pyproject.toml declares every key, its type
and range, and the framework resolves each one into app.config, typed,
right after inject_config: the default, the product's [tool.splent.config],
then the environment. A value of the wrong type (a port that is not a
number) stops the start there, naming the key. transport.check_settings
then refuses the combinations no product means, when the feature starts.

MAIL_LAYOUT is how a mail written as text alone looks: empty sends the text
alone, ``branded`` adds an HTML part in the site's colours (layout.py).
"""


def inject_config(app):
    """Nothing to derive: the framework resolves every declared key."""
