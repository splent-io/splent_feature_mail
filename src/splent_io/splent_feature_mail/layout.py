"""The HTML part a product's mails get when their sender writes only text.

With MAIL_LAYOUT ``branded``, MailService.send builds the HTML part of a mail
sent without one from its text part, in the product's colours: the site's
name on a band of its primary colour, the paragraphs of the text, each line
``Label: https://...`` as a button with its label, a block of
``Label: value`` lines as a small table, a log or a traceback in a fixed
font, and the site's name and address at the foot. Empty (the default)
sends text alone, as before.

The text part is never changed, and the HTML part carries exactly its links
(services._same_links checks it): the foot names the site's address
without a scheme, so it is no link of its own. Everything from the text is
escaped. The markup is what mail clients render: tables, inline styles, no
image, font or script from elsewhere, 600 pixels wide at most, with a
stylesheet for the clients that follow the reader's dark mode.
"""

from __future__ import annotations

import html as html_lib
import json
import re

from flask import current_app, has_request_context, request
from flask_babel import get_locale, gettext

#: The values MAIL_LAYOUT takes.
OFF = ""
BRANDED = "branded"

#: The primary colour when the product names none, or names one that is
#: not a plain hex colour.
DEFAULT_PRIMARY = "#0d6efd"
_HEX = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")

#: A link, as it appears in a text part or in an HTML one (an href, or the
#: address written out), and what closes a sentence, which is not part of it.
LINK = re.compile(r"https?://[^\s<>\"']+")
TRAILING = ".,;:!?)]}"

#: A line that is a label and a link, and nothing else: a button.
_BUTTON = re.compile(r"^\s*([^:\n]{1,40}?)\s*:\s*(https?://\S+)\s*$")
#: A line that is a short label and a value: a row of a small table.
_FIELD = re.compile(r"^\s*([^\s:][^:\n]{0,29}?)\s*:\s+(\S.*)$")

_FONT = (
    "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',"
    "Arial,sans-serif"
)
_MONO = "ui-monospace,SFMono-Regular,Menlo,Consolas,'Liberation Mono',monospace"
_TEXT = "#1f2328"
_MUTED = "#59636e"
_PAGE = "#f3f4f6"
_CARD = "#ffffff"
_RULE = "#e5e7eb"


def linkify(text: str, style: str = "") -> str:
    """``text`` escaped, its links made links: the anchor and the address it
    shows are the link itself, so the HTML carries the text's links. ``style``
    goes in each anchor's style attribute."""
    attribute = f' style="{style}"' if style else ""
    pieces, done = [], 0
    for match in LINK.finditer(text or ""):
        link = match.group(0).rstrip(TRAILING)
        pieces.append(html_lib.escape(text[done : match.start()]))
        shown = html_lib.escape(link)
        pieces.append(f'<a href="{shown}"{attribute}>{shown}</a>')
        done = match.start() + len(link)
    pieces.append(html_lib.escape((text or "")[done:]))
    return "".join(pieces)


_ANCHOR = "color:inherit;text-decoration:underline"


def _button_of(line: str):
    """(label, link) when ``line`` is a label and one link and nothing else,
    the link cut as services.links cuts it; None otherwise."""
    match = _BUTTON.match(line)
    if not match:
        return None
    link = match.group(2).rstrip(TRAILING)
    if (
        not link
        or not LINK.fullmatch(link)
        or match.group(2)[len(link) :].strip(TRAILING)
    ):
        return None
    return match.group(1), link


def enabled(app=None) -> bool:
    return str((app or current_app).config.get("MAIL_LAYOUT") or OFF) == BRANDED


def primary_colour(tokens) -> str:
    """The product's primary colour from THEME_TOKENS (an object, or the
    JSON a product's environment gives), when it is a plain hex colour."""
    if isinstance(tokens, str):
        try:
            tokens = json.loads(tokens) if tokens.strip() else {}
        except ValueError:
            tokens = {}
    colour = tokens.get("primary") if isinstance(tokens, dict) else None
    if isinstance(colour, str) and _HEX.match(colour.strip()):
        return colour.strip()
    return DEFAULT_PRIMARY


def site_address(app=None) -> str:
    """Where the site answers, without a scheme: the request's host, or
    SERVER_NAME; empty when neither is known."""
    if has_request_context():
        return request.host
    return str((app or current_app).config.get("SERVER_NAME") or "")


def _is_code(block: str) -> bool:
    lines = block.splitlines()
    return block.lstrip().startswith("Traceback") or any(
        line.startswith(("  ", "\t")) for line in lines[1:]
    )


def _button(label: str, link: str, colour: str, fallback: str) -> str:
    shown = html_lib.escape(link)
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        'style="margin:8px 0 18px 0">'
        f'<tr><td style="border-radius:6px;background:{colour}">'
        f'<a href="{shown}" class="mail-button" style="display:inline-block;'
        f"padding:11px 22px;font-family:{_FONT};font-size:15px;font-weight:600;"
        'color:#ffffff;text-decoration:none;border-radius:6px">'
        f"{html_lib.escape(label)}</a></td></tr></table>"
        f'<p class="mail-muted" style="margin:0 0 18px 0;font-size:12px;'
        f'line-height:1.5;color:{_MUTED};word-break:break-all">'
        f"{html_lib.escape(fallback)} "
        f'<a href="{shown}" style="color:{_MUTED}">{shown}</a></p>'
    )


def _fields(rows) -> str:
    cells = "".join(
        "<tr>"
        f'<td class="mail-muted" style="padding:3px 14px 3px 0;color:{_MUTED};'
        f'white-space:nowrap;vertical-align:top">{html_lib.escape(label)}</td>'
        f'<td style="padding:3px 0;font-weight:600;vertical-align:top">'
        f"{linkify(value, _ANCHOR)}</td></tr>"
        for label, value in rows
    )
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        f'style="margin:0 0 16px 0;font-size:15px;line-height:1.5">{cells}</table>'
    )


def _paragraph(lines) -> str:
    return (
        '<p style="margin:0 0 16px 0">'
        + "<br>\n".join(linkify(x, _ANCHOR) for x in lines)
        + "</p>"
    )


def _block(block: str, colour: str, fallback: str) -> str:
    """One paragraph of the text, as what its lines are."""
    if _is_code(block):
        return (
            f'<pre class="mail-code" style="margin:0 0 16px 0;padding:12px;background:{_PAGE};'
            f"border-radius:6px;font-family:{_MONO};font-size:12px;line-height:1.45;"
            f'white-space:pre-wrap;word-break:break-word;color:{_TEXT}">'
            f"{linkify(block, _ANCHOR)}</pre>"
        )
    lines = block.splitlines()
    fields = [_FIELD.match(line) for line in lines]
    if len(lines) > 1 and all(fields) and not any(LINK.search(x) for x in lines):
        return _fields((m.group(1), m.group(2)) for m in fields)
    out, run = [], []
    for line in lines:
        button = _button_of(line)
        if button:
            if run:
                out.append(_paragraph(run))
                run = []
            out.append(_button(button[0], button[1], colour, fallback))
        else:
            run.append(line)
    if run:
        out.append(_paragraph(run))
    return "".join(out)


def branded_html(
    subject: str,
    text: str,
    *,
    site: str,
    colour: str = DEFAULT_PRIMARY,
    address: str = "",
    lang: str = "en",
    sent_by: str = "",
    fallback: str = "",
) -> str:
    """The HTML part for ``text``, in ``site``'s colours. Pure: what the app
    knows (the site, its colour, its address, the words of the foot) comes
    in as arguments."""
    colour = colour if _HEX.match(colour or "") else DEFAULT_PRIMARY
    blocks = [b for b in re.split(r"\n\s*\n", (text or "").strip()) if b.strip()]
    body = "\n".join(_block(b, colour, fallback) for b in blocks)
    foot = html_lib.escape(sent_by or site)
    if address:
        foot += " &middot; " + html_lib.escape(address)
    return f"""<!doctype html>
<html lang="{html_lib.escape(lang)}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="supported-color-schemes" content="light dark">
<title>{html_lib.escape(subject or "")}</title>
<style>
@media (prefers-color-scheme: dark) {{
  body, .mail-page {{ background:#111418 !important; }}
  .mail-card {{ background:#1c2128 !important; color:#e6edf3 !important; border-color:#30363d !important; }}
  .mail-muted {{ color:#9da7b3 !important; }}
  .mail-code {{ background:#0d1117 !important; color:#e6edf3 !important; }}
}}
</style>
</head>
<body style="margin:0;padding:0;background:{_PAGE}">
<table role="presentation" class="mail-page" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:{_PAGE}">
<tr><td align="center" style="padding:24px 12px">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:600px">
<tr><td style="background:{colour};border-radius:8px 8px 0 0;padding:16px 24px;font-family:{_FONT};font-size:18px;font-weight:700;color:#ffffff">{html_lib.escape(site)}</td></tr>
<tr><td class="mail-card" style="background:{_CARD};border-radius:0 0 8px 8px;padding:24px;font-family:{_FONT};font-size:15px;line-height:1.55;color:{_TEXT};border:1px solid {_RULE};border-top:0">
{body}
</td></tr>
<tr><td class="mail-muted" style="padding:14px 8px;font-family:{_FONT};font-size:12px;line-height:1.5;color:{_MUTED};text-align:center">{foot}</td></tr>
</table>
</td></tr>
</table>
</body>
</html>
"""


def render(subject: str, text: str, app=None) -> str:
    """The HTML part for a mail of ``app``, with its settings and in the
    language of the moment (the sender's, which wrote the text)."""
    app = app or current_app
    address = site_address(app)
    site = str(app.config.get("SITE_NAME") or address or "")
    try:
        lang = str(get_locale() or "en")
    except Exception:
        lang = "en"
    return branded_html(
        subject,
        text,
        site=site,
        colour=primary_colour(app.config.get("THEME_TOKENS")),
        address=address if address != site else "",
        lang=lang,
        sent_by=gettext("Sent by %(site)s", site=site) if site else "",
        fallback=gettext("If the button does not work, open this address:"),
    )
