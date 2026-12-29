"""Emails with a link to choose a password. Off until SMTP_USER and SMTP_PASS are set."""

import html
import logging
import os
import smtplib
from email.message import EmailMessage
from email.utils import formataddr

log = logging.getLogger("mailer")

HOST, PORT = os.getenv("SMTP_HOST", "smtp.gmail.com"), int(os.getenv("SMTP_PORT", "465"))
USER, PASSWORD = os.getenv("SMTP_USER", ""), os.getenv("SMTP_PASS", "")
FROM_NAME = os.getenv("SMTP_FROM_NAME", "Caller Agent")
SITE_URL = os.getenv("SITE_URL", "http://localhost:5180/")


def ready() -> bool:
    return bool(USER and PASSWORD)


def password_email(to: str, token: str, new: bool) -> EmailMessage:
    link = f"{SITE_URL}#/reset?token={token}"
    if new:
        subject, action = "Your Caller Agent login is ready", "Choose your password"
        why = "An account has been made for you. Choose a password to log in. This link works for 3 days."
    else:
        subject, action = "Reset your Caller Agent password", "Reset password"
        why = "Use this link to choose a new password. It works for 1 hour."
    ending = "If you weren't expecting this email, you can ignore it."
    message = EmailMessage()
    message["Subject"], message["To"] = subject, to
    message["From"] = formataddr((FROM_NAME, USER))
    message.set_content(f"{why}\n\n{link}\n\nYou log in with {to}.\n\n{ending}\n")
    message.add_alternative(
        f"""<!doctype html><html><body style="margin:0;padding:24px;background:#fbf3e3;color:#3a2416;
font:16px/1.55 -apple-system,'Segoe UI',Roboto,Arial,sans-serif">
<div style="max-width:460px;margin:auto;padding:28px;background:#fefaf1;border:1px solid #ecdcbd;border-radius:12px">
<p style="margin:0 0 16px;font-weight:700;font-size:20px">{subject}</p><p>{why}</p>
<p style="margin:24px 0"><a href="{html.escape(link)}" style="display:inline-block;padding:12px 20px;
background:#b04a08;color:#fff;text-decoration:none;border-radius:9px;font-weight:600">{action}</a></p>
<p>You log in with <b>{html.escape(to)}</b>.</p><p style="color:#725d4b;font-size:14px">{ending}</p>
</div></body></html>""",
        subtype="html",
    )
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
