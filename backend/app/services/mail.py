import asyncio
import smtplib
import ssl
from email.message import EmailMessage

import structlog

from app.core.config import Settings

log = structlog.get_logger()


def _send(settings: Settings, message: EmailMessage) -> None:
    context = ssl.create_default_context()
    if settings.smtp_port == 465:
        smtp: smtplib.SMTP = smtplib.SMTP_SSL(
            settings.smtp_host, settings.smtp_port, timeout=10, context=context
        )
    else:
        smtp = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10)
    with smtp:
        if settings.smtp_starttls and settings.smtp_port != 465:
            smtp.starttls(context=context)  # verifies the certificate and host name
        if settings.smtp_username and settings.smtp_password:
            smtp.login(settings.smtp_username, settings.smtp_password.get_secret_value())
        smtp.send_message(message)


async def send_password_link(settings: Settings, to: str, token: str, invite: bool) -> None:
    message = EmailMessage()
    message["From"] = settings.mail_from
    message["To"] = to
    message["Subject"] = "You have been invited" if invite else "Reset your password"
    # The token sits in the fragment, which browsers do not send to servers or proxies.
    message.set_content(
        f"Choose a password:\n\n{settings.public_url}/reset-password#token={token}\n\n"
        "If you did not expect this, ignore this email."
    )
    try:
        await asyncio.to_thread(_send, settings, message)
    except (OSError, smtplib.SMTPException):
        log.exception("mail_send_failed")
