"""Emails with a link to choose a password. Off until SMTP_USER and SMTP_PASS are set."""

import html
import logging
import os
import smtplib
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

log = logging.getLogger("mailer")

HOST, PORT = os.getenv("SMTP_HOST", "smtp.gmail.com"), int(os.getenv("SMTP_PORT", "465"))
USER, PASSWORD = os.getenv("SMTP_USER", ""), os.getenv("SMTP_PASS", "")
FROM_NAME = os.getenv("SMTP_FROM_NAME", "Caller Agent")
SITE_URL = os.getenv("SITE_URL", "http://localhost:5180/")


def ready() -> bool:
    return bool(USER and PASSWORD)


FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
# Mail apps ignore stylesheets, so every style is on its element. No images: they get blocked and look like spam.
BARS = "".join(
    f'<span style="display:inline-block;width:4px;height:{height}px;margin-right:3px;border-radius:2px;'
    f'background:{color};vertical-align:middle"></span>'
    for height, color in ((10, "#b04a08"), (18, "#d97706"), (13, "#b04a08"))
)
PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light"><title>{subject}</title></head>
<body style="margin:0;padding:0;background:#faf6ee">
<div style="display:none;max-height:0;overflow:hidden">{why}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#faf6ee"><tr>
<td align="center" style="padding:40px 16px">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:480px;font-family:{font}">
<tr><td style="padding:0 4px 20px;font-size:15px;font-weight:600;color:#3a2416">{bars}&nbsp;{name}</td></tr>
<tr><td style="padding:36px 32px;background:#ffffff;border:1px solid #efe6d6;border-radius:16px">
<h1 style="margin:0 0 12px;font-size:22px;line-height:1.3;font-weight:600;color:#26150b">{title}</h1>
<p style="margin:0 0 28px;font-size:15px;line-height:1.6;color:#5f4c3e">{why}</p>
<table role="presentation" cellpadding="0" cellspacing="0"><tr><td style="border-radius:10px;background:#b04a08">
<a href="{link}" style="display:inline-block;padding:13px 24px;font-size:15px;font-weight:600;color:#ffffff;
text-decoration:none;border-radius:10px">{action}</a></td></tr></table>
<p style="margin:28px 0 0;font-size:13px;line-height:1.6;color:#7d6a5b">{expires} Your login email is {to}.</p>
</td></tr>
<tr><td style="padding:20px 4px 0;font-size:13px;line-height:1.6;color:#7d6a5b">{ending}</td></tr>
</table></td></tr></table></body></html>"""


def password_email(to: str, token: str, new: bool) -> EmailMessage:
    link = f"{SITE_URL}#/reset?token={token}"
    if new:
        subject, title, action = f"Set up your {FROM_NAME} login", "Set up your login", "Choose a password"
        why = f"Your {FROM_NAME} account is ready. Choose a password to start using it."
        expires, ending = "This link works for 3 days.", "Not expecting this? You can ignore this email."
    else:
        subject, title, action = f"Reset your {FROM_NAME} password", "Reset your password", "Choose a new password"
        why = "We received a request to change the password for your account."
        expires = "This link works for 1 hour."
        ending = "Didn't ask for this? You can ignore this email. Your password stays the same."
    message = EmailMessage()
    message["Subject"], message["To"] = subject, to
    message["From"] = formataddr((FROM_NAME, USER))
    # Spam filters expect these on every email
    message["Date"] = formatdate()
    message["Message-ID"] = make_msgid(domain=USER.partition("@")[2] or "localhost")
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(f"{title}\n\n{why}\n\n{action}:\n{link}\n\n{expires} Your login email is {to}.\n\n{ending}\n")
    words = {"subject": subject, "title": title, "why": why, "action": action, "link": link, "to": to,
             "expires": expires, "ending": ending, "name": FROM_NAME}  # fmt: skip
    page = PAGE.format(font=FONT, bars=BARS, **{key: html.escape(text) for key, text in words.items()})
    message.add_alternative(page, subtype="html")
    return message


def send(message: EmailMessage) -> bool:
    try:
        if PORT == 465:
            server = smtplib.SMTP_SSL(HOST, PORT, timeout=15)
        else:
            server = smtplib.SMTP(HOST, PORT, timeout=15)
            server.starttls()
        with server:
            server.login(USER, PASSWORD)
            server.send_message(message)
        return True
    except (OSError, smtplib.SMTPException) as error:
        log.error("Email not sent: %s", type(error).__name__)
        return False
