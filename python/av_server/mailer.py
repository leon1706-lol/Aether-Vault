"""Outgoing mail through an SMTP server the operator configures. Mails are queued in `email_outbox` and retried."""
from __future__ import annotations

import asyncio
import logging
import os
import smtplib
import ssl
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path

from sqlalchemy import select

from .database import system_session_factory
from .models import DBEmailOutbox, utcnow_naive

logger = logging.getLogger(__name__)
TEMPLATES = Path(__file__).parent / "mail_templates"
# Every readable template, listed once: render() looks names up here and never builds a path from its arguments.
_FILES = {tuple(p.name.removesuffix(".txt").rsplit(".", 1)): p for p in TEMPLATES.glob("*.txt")}
MAX_ATTEMPTS = 8
LOCALES = ("en", "de")


class MailNotConfigured(RuntimeError):
    """AV_SMTP_HOST is unset."""


def configured() -> bool:
    return bool(os.environ.get("AV_SMTP_HOST"))


def render(template: str, locale: str, **values: str) -> tuple[str, str]:
    """(subject, body) from `mail_templates/<template>.<locale>.txt`; the first line is the subject."""
    path = _FILES.get((template, locale if locale in LOCALES else "en"))
    if path is None:
        raise ValueError(f"unknown mail template: {template!r}")
    subject, _, body = path.read_text(encoding="utf-8").partition("\n")
    clean = {key: str(value).replace("\r", " ").replace("\n", " ") for key, value in values.items()}
    return subject.format(**clean), body.lstrip("\n").format(**clean)


def queue(db, to_address: str, template: str, locale: str = "en", **values: str) -> None:
    """Adds the mail to `db`'s transaction; `db` must be a bypass session."""
    subject, body = render(template, locale, **values)
    db.add(DBEmailOutbox(to_address=to_address, subject=subject, body=body, send_after=utcnow_naive()))


def _send(to_address: str, subject: str, body: str) -> None:
    host = os.environ.get("AV_SMTP_HOST")
    if not host:
        raise MailNotConfigured("AV_SMTP_HOST is not set")
    port = int(os.environ.get("AV_SMTP_PORT", "587"))
    security = os.environ.get("AV_SMTP_SECURITY", "starttls")  # starttls | tls | none (local test inboxes)
    message = EmailMessage()
    message["From"] = os.environ.get("AV_SMTP_FROM") or os.environ.get("AV_SMTP_USER") or "aether-vault@localhost"
    message["To"] = to_address
    message["Subject"] = subject
    message.set_content(body)
    context = ssl.create_default_context()
    factory = smtplib.SMTP_SSL if security == "tls" else smtplib.SMTP
    extra = {"context": context} if security == "tls" else {}
    with factory(host, port, timeout=20, **extra) as smtp:
        if security == "starttls":
            smtp.starttls(context=context)
        if os.environ.get("AV_SMTP_USER"):
            smtp.login(os.environ["AV_SMTP_USER"], os.environ.get("AV_SMTP_PASSWORD", ""))
        smtp.send_message(message)


async def deliver_pending(now: datetime | None = None, limit: int = 20) -> int:
    """Sends what is due and returns how many went out. Rows are locked, so two servers never send one twice."""
    if not configured():
        return 0
    now = now or utcnow_naive()
    sent = 0
    async with system_session_factory() as db:
        db.info["bypass_rls"] = True
        rows = (await db.execute(
            select(DBEmailOutbox).where(DBEmailOutbox.sent_at.is_(None), DBEmailOutbox.send_after <= now,
                                        DBEmailOutbox.attempts < MAX_ATTEMPTS)
            .order_by(DBEmailOutbox.send_after).limit(limit).with_for_update(skip_locked=True)
        )).scalars().all()
        for row in rows:
            row.attempts += 1
            try:
                await asyncio.to_thread(_send, row.to_address, row.subject, row.body)
                row.sent_at, row.last_error, row.body = now, None, ""  # a delivered link is not kept
                sent += 1
            except Exception as exc:
                logger.warning("mail delivery failed: %s", type(exc).__name__)
                row.last_error = type(exc).__name__
                row.send_after = now + timedelta(minutes=2 ** row.attempts)
        await db.commit()
    return sent
