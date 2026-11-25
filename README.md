# splent_feature_mail

The `mail` feature of a [SPLENT](https://splent.io) product line.

Transactional mail over SMTP, for every other feature: `MailService`, an
outbox that records each mail with its state, its attempts and the last
error, retries in the background through the framework's task runner, a
screen for administrators with the mails that failed (`/admin/mail`), and
`splent feature:mail test` to check the settings. Standard library only
(`smtplib`, `email`), no third-party dependency.

A SPLENT feature is a Python package that a product composes with others.
Its models, routes, services, templates and hooks are registered when the
product starts. What this feature provides and requires is listed in the
`[tool.splent.contract]` section of `pyproject.toml`, which
`splent feature:contract --write` keeps in sync with the source.

## Sending a mail

```python
from splent_framework.services.service_locator import service_proxy

mail = service_proxy("MailService")
mail.send("ada@example.org", "Password changed", body)
mail.send(
    "ada@example.org",
    "Reset your password",
    body,
    html=html_body,
)
```

`send(to, subject, body, reply_to=None, *, html=None, sensitive=None, hold=None)`
returns True when the mail went or is on its way, False when it could not
go. It raises nothing for a transport error, which is logged, recorded and
shown on `/admin/mail`. It raises `ValueError` for a header with a line
break and for an HTML part whose links are not the text's.

- `to` is an address or a list of them, `body` the plain-text part.
- `html` is the HTML part, sent as the text's alternative. It carries the
  same links as `body`, so a reader whose client shows one part only can
  follow every link; `send` refuses it otherwise, counting the links that
  differ and never quoting one. `html_from_text(body)` (also
  `MailService.html_from_text`) builds one from the text, escaped, with its
  paragraphs and its links, for a caller that has no HTML template yet.
  Without one, a product with `MAIL_LAYOUT=branded` gets one built from the
  text in its colours (see [The branded layout](#the-branded-layout)).
- `sensitive` says whether a link in the mail carries a secret, a token
  that opens something. None, the default, takes any link to carry one;
  False says none does; True withholds the whole body, link or not (a
  one-time code).
- `hold` is a tag that keeps the mail waiting until it is released (see
  [Held mails](#held-mails)).

## The branded layout

A product sets `MAIL_LAYOUT=branded` to give every mail its features write
as text alone an HTML part in the site's colours, without changing those
features. The text part is sent as it was written; the HTML part is built
from it (`layout.py`):

- a band with the site's name (`SITE_NAME`) in its primary colour
  (`"primary"` in `THEME_TOKENS`, when it is a hex colour; `#0d6efd`
  otherwise);
- the paragraphs of the text, blank lines between them, single line breaks
  kept, every link a link;
- a line that is a label and a link and nothing else, `Go in:
  https://...`, as a button with the label, and the address below it for a
  client that shows no button;
- a paragraph whose lines are all `Label: value` as a two-column table;
- a log or a traceback (indented lines) in a fixed font;
- the site's name and address at the foot.

Everything from the text is escaped. The markup is the kind mail clients
render (tables, inline styles, 600 pixels wide at most, no image, font or
script from elsewhere), with a stylesheet for the clients that follow the
reader's dark mode. The foot names the address without a scheme, so the
HTML part carries exactly the text's links, as `send` requires; a part
that could not be built, or would not, is left out and the text goes alone.
A mail whose sender passes `html` keeps it. What the outbox keeps follows
`sensitive` as for any mail: links cut, or no body at all.

Empty, the default, sends text alone, as before.

## The outbox

Every mail is written to `mail_outbox` before anything is sent, on a
connection of its own and committed at once. It never waits for the
caller's transaction and never commits what the caller left pending, so a
mail is recorded whatever the caller does next, as it was sent whatever the
caller did next when `send` talked to the server itself.

| State | Means |
|---|---|
| `queued` | Waiting for an attempt, the first or a retry |
| `sending` | An attempt is under way, claimed in one `UPDATE` |
| `sent` | The server took it |
| `failed` | Nothing more is tried: its attempts ran out, the server refused it for good (a 5xx answer, every recipient refused, no STARTTLS), or it carried a link and its one attempt failed |
| `held` | Waiting for `splent feature:mail release` (1.6.0 and later) |

A row keeps the recipients, the sender, the subject, both parts,
`retryable`, the `attempts` of its current round, `last_error` (the
exception's type and message, never a traceback) and when it was created,
last tried and sent.

### No body that carries a token

A link in a reset or confirmation mail opens an account, and a copy of the
outbox must open nothing. So what is kept depends on `sensitive`:

| The mail | Kept | Sent |
|---|---|---|
| No link, or `sensitive=False` | Whole, `retryable` | In the background by the task runner, retried |
| A link and `sensitive` left out | Every link cut to its site, `https://hub.example.org/[link removed]`, not `retryable` | Once, at once, by the process that holds it whole; `send` answers whether the server took it |
| `sensitive=True` | No body, a line saying it was withheld, not `retryable` | As above |

A mail that is not retryable is never sent again from the outbox, by the
task runner, the sweep or an administrator, since that would mean keeping
its token. Whoever waits for the link asks for a new one, which mints a new
token: the reset form, confirmemail's resend (at most one every
`CONFIRM_EMAIL_RESEND_SECONDS`, five minutes) and auth's
`/account/confirm-email`. The alternative, keeping what the mail is
rendered from and minting the token at send time, would make every caller
hand over a renderer instead of a body, and build its links outside the
request, where `SERVER_NAME` has to be set; it was left out.

### Retries

A retryable mail goes to `tasks.deliver` through `splent_framework.tasks`,
so `TASKS_MODE` decides where it runs: a thread of the web process (the
default), an RQ worker (`rq`) or the caller (`sync`, the tests). A failure
that may pass (a dropped connection, a timeout, a 4xx answer) is tried
again after 1, 2, 4, 8 and 16 minutes, six attempts over about half an
hour; a permanent one fails at once. An attempt claims its row (`queued` to
`sending` in one `UPDATE`), so two attempts never send it both. When the
runner cannot take the mail (`rq` with Redis down), one attempt is made in
the caller, and the sweep sends it later if that fails too.

In thread mode a retry waits in the web process, and a restart loses it.
The sweep, `splent feature:mail retry`, sends every mail queued and idle for
20 minutes and takes back an attempt that has not settled in 10 (its
process died), one attempt each, in the command, whatever `TASKS_MODE` says.
A process that dies after the server took a mail and before the row said so
leaves it to the sweep, and the mail may arrive twice: delivery is at least
once.

A database the migration has not reached yet has no outbox: `send` then
sends at once, as before, and logs it.

### Held mails

A mail can wait until whoever sent it says it can go: `send(..., hold="rb2")`
keeps it whole in the outbox, `held` under the tag `rb2`, and nothing sends
it, the sweep included, until `splent feature:mail release --tag rb2`
queues its batch. A migration holds this way the notices a rollback would
make false, until it can no longer be rolled back. A held mail is sent from
its row, so only one whose links carry no secret can wait (`sensitive=False`
for harmless links); `send` refuses any other, and a tag that is not 1 to
64 letters, digits, `.`, `_` or `-`, with `ValueError`. Without the outbox a
mail to hold is not sent at all: `send` answers False. A process that
writes the outbox directly holds a mail with `state = 'held'` and its
`hold_tag`, `retryable` true. Released, a mail is a mail like any other,
tried, retried and swept, and keeps its tag, which says what batch it came
in. Held mails came in 1.6.0 (`mail0002_held`); the downgrade fails every
mail still held, saying the batch it waited with, so an administrator sees
it and sends it again or discards it.

## For administrators

`/admin/mail`, in the Administration section of the menu (`mail_outbox`,
order 90, with the number of failed mails as its badge), shows the mails
that failed and the ones waiting for another attempt, with the reason. A
failed retryable mail can be sent again, which starts a new round of
attempts in the background, or discarded. One that carried a link is marked
so and has no "Send again". The batches held are listed with how many mails
each holds and the command that releases it.

## Commands

```bash
splent feature:mail test someone@example.org   # one mail now, and the server's answer
splent feature:mail retry                      # what lost its retries
splent feature:mail retry --failed             # ...and a new round for the failed
splent feature:mail purge                      # what is older than MAIL_OUTBOX_KEEP_DAYS
splent feature:mail release                    # the batches held, and how many each holds
splent feature:mail release --tag rb2          # send the mails held under rb2 now
splent feature:mail release --tag rb2 --dry-run
```

`release --tag` queues every mail held under the tag and tries each once, in
the command, whatever `TASKS_MODE` says; one that fails waits for the sweep,
as any other. `--dry-run` says how many it would send.

`test` prints where mail goes and how (never the password), sends a mail
with a text and an HTML part through the outbox, tried once in the command,
and exits 1 with the server's answer when it did not go.

`retry` and `purge` are the feature's periodic jobs `mail.retry`, every 15
minutes, and `mail.purge`, daily at 04:20, declared in
`[tool.splent.schedule]`: the product's app runs them (the framework's
scheduler, in the production profile), so nothing is set up on the host.
The product moves one, changes its timeout or turns it off in its own
`[tool.splent.schedule]`, and `splent schedule:list` shows when each runs
next and how it last ended.

Both exit with 0 when there is nothing to do.

## Configuration

| Variable | Type | Default | Meaning |
|---|---|---|---|
| `MAIL_HOST` | str | `localhost` | The SMTP server. splent_feature_mailhog points it at its container in development |
| `MAIL_PORT` | int, `1` to `65535` | 1025 | 587 with `MAIL_USE_TLS`, 465 with `MAIL_USE_SSL` |
| `MAIL_USE_TLS` | bool | false | STARTTLS on a plain connection |
| `MAIL_USE_SSL` | bool | false | TLS from the first byte. Not with `MAIL_USE_TLS` |
| `MAIL_TLS_VERIFY` | bool | true | Whether either TLS checks the server's certificate and name |
| `MAIL_USERNAME` | str | empty | The account the app signs in with. Empty sends without signing in |
| `MAIL_PASSWORD` | secret | empty | Its password, a secret: only in the deployment's `.env` |
| `MAIL_FROM` | str, matches `.+@.+` | `no-reply@localhost` | The sender. The admin panel's Sender setting wins when filled in |
| `MAIL_TIMEOUT` | int, `1` to `300` | 10 | Seconds each exchange with the server may take |
| `MAIL_OUTBOX_KEEP_DAYS` | int, at least `1` | 30 | Days a mail sent or given up on stays in the outbox |
| `MAIL_LAYOUT` | enum: empty, `branded` | empty | `branded` adds an HTML part in the site's colours to a mail written as text alone |

`[tool.splent.config_schema]` types each one, all but `MAIL_LAYOUT` (the
product's choice) bound to the deployment,
and splent_framework 1.22 resolves them when the app starts: a port that is
not a number, a sender without an `@` or a password in the product's
`pyproject.toml` stops the start, naming the key. Then the feature refuses
what no product means:

- `MAIL_USE_TLS` and `MAIL_USE_SSL` together;
- `MAIL_TLS_VERIFY=false` outside development;
- in production, a `MAIL_USERNAME` with neither TLS nor SSL, which would
  send the password in clear.

Production on the development defaults (`localhost:1025`) is logged.

### TLS

Both TLS ways verify the server's certificate and its name with
`ssl.create_default_context()`. smtplib without a context verifies neither,
so whoever sat between the app and the server read the login and every
reset link. `MAIL_TLS_VERIFY=false` skips the check only in development
with splent_feature_mailhog installed; anywhere else the start refuses it,
and so does every attempt. MailHog itself speaks plain SMTP, which is what
splent_feature_mailhog sets (`MAIL_HOST`, `MAIL_PORT`, no TLS, no login).

## Use it in a product

```bash
splent feature:add splent_feature_mail
splent db:upgrade
```

It requires no other feature; with settings, the panel's Sender setting
fills `MAIL_FROM`. In the OpenHubs line it is an optional feature of
`plataforma`, which reset, confirmemail and mailhog require, and so do the
`email` backend and the `email` alert channel of observability
(`errors_email => mail`, `alerts_email => mail`): they all send through
`MailService`.

## Develop

```bash
splent feature:test splent_feature_mail
splent feature:contract splent_feature_mail
```

## Release

```bash
splent feature:release splent_feature_mail --dry-run --bump minor
splent feature:release splent_feature_mail
```

The first command rehearses the release and changes nothing. The second
publishes it to the git forge and to PyPI, and a PyPI version is permanent.
