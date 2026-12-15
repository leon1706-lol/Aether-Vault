"""Encrypt existing webhook signing secrets at rest — v1.10.0

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-14

A data migration: every `webhooks.secret` still in plaintext is encrypted under AV_SECRET_KEY. With no key set (or no
`cryptography`) it changes nothing, and new secrets stay plaintext until a key is configured. Downgrade decrypts
back to plaintext when the key is available; ciphertext without the key is left alone.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0019"
down_revision: Union[str, None] = "0018"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _rewrite(convert) -> None:
    if op.get_context().as_sql:  # offline `--sql` rendering has no rows to read
        return
    bind = op.get_bind()
    rows = bind.execute(sa.text("SELECT id, secret FROM webhooks WHERE secret IS NOT NULL")).fetchall()
    for row_id, secret in rows:
        try:
            new = convert(secret)
        except Exception:  # no key, or ciphertext under a different key: leave that row untouched
            continue
        if new != secret:
            bind.execute(sa.text("UPDATE webhooks SET secret = :s WHERE id = :i"), {"s": new, "i": row_id})


def upgrade() -> None:
    from av_server.sso_crypto import encrypt_value

    _rewrite(encrypt_value)


def downgrade() -> None:
    from av_server.sso_crypto import decrypt_value

    _rewrite(decrypt_value)
