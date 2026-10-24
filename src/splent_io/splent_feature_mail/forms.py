from flask_wtf import FlaskForm


class OutboxActionForm(FlaskForm):
    """The CSRF token of a button on the outbox's screen (send again,
    discard). It asks nothing else: the mail is in the address."""
