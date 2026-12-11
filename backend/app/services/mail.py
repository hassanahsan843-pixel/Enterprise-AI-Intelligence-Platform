import asyncio
import smtplib
from email.message import EmailMessage

import structlog

from app.core.config import Settings

log = structlog.get_logger()


def _send(settings: Settings, message: EmailMessage) -> None:
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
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
