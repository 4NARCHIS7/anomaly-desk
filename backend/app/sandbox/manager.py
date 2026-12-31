"""Copy-on-Write sandbox session creation, hashed token/IP lookup, and quota guards."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import Settings
from backend.app.domain.enums import SandboxStatus
from backend.app.models import Sandbox


class SandboxError(Exception):
    """Base error for sandbox lifecycle operations."""


class SandboxQuotaError(SandboxError):
    """Raised when per-IP or global active sandbox quota is exceeded."""


class SandboxNotFoundError(SandboxError):
    """Raised when a sandbox token or ID does not exist."""


class SandboxExpiredError(SandboxError):
    """Raised when a sandbox session has expired or been closed."""


@dataclass(frozen=True, slots=True)
class CreatedSandbox:
    """Newly created sandbox plus the one-time raw session token."""

    sandbox: Sandbox
    raw_token: str


def hash_sandbox_token(raw_token: str) -> str:
    """Hash a raw sandbox bearer token with SHA-256 before storing or looking up."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def hash_client_ip(client_ip: str, salt: str) -> str:
    """Compute a salted HMAC-SHA256 digest for client IP quota checks (no raw IP PII)."""
    return hmac.new(
        salt.encode("utf-8"),
        client_ip.strip().encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


async def create_sandbox(
    session: AsyncSession,
    *,
    client_ip: str,
    settings: Settings,
    now: datetime | None = None,
) -> CreatedSandbox:
    """Create a CoW sandbox enforcing per-IP (default <=3) and global (<=25 active) quotas."""
    current_time = now or datetime.now(UTC)
    ip_hash = hash_client_ip(client_ip, settings.webhook_hmac_secret.get_secret_value())

    # Serialize quota checks & INSERT (strict lock order: global -> ip_hash, zero TOCTOU/deadlock)
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtext("sandbox_quota:global"))))
    await session.execute(
        select(func.pg_advisory_xact_lock(func.hashtext(f"sandbox_quota:ip:{ip_hash}")))
    )

    active_for_ip = await session.scalar(
        select(func.count())
        .select_from(Sandbox)
        .where(
            Sandbox.client_ip_hash == ip_hash,
            Sandbox.status == SandboxStatus.ACTIVE.value,
            Sandbox.expires_at > current_time,
        )
    )
    if (active_for_ip or 0) >= settings.sandbox_max_per_ip:
        raise SandboxQuotaError(
            f"Active sandbox limit ({settings.sandbox_max_per_ip}) reached for this client IP."
        )

    total_active = await session.scalar(
        select(func.count())
        .select_from(Sandbox)
        .where(
            Sandbox.status == SandboxStatus.ACTIVE.value,
            Sandbox.expires_at > current_time,
        )
    )
    if (total_active or 0) >= settings.sandbox_max_active:
        raise SandboxQuotaError(
            f"Global active sandbox quota ({settings.sandbox_max_active}) reached."
        )

    raw_token = f"sbx_{secrets.token_urlsafe(24)}"
    sandbox = Sandbox(
        id=uuid.uuid4(),
        token_hash=hash_sandbox_token(raw_token),
        client_ip_hash=ip_hash,
        status=SandboxStatus.ACTIVE.value,
        override_row_count=0,
        total_upload_bytes=0,
        expires_at=current_time + timedelta(minutes=settings.sandbox_ttl_minutes),
        created_at=current_time,
        last_seen_at=current_time,
    )
    session.add(sandbox)
    await session.flush()
    return CreatedSandbox(sandbox=sandbox, raw_token=raw_token)


async def get_active_sandbox_by_token(
    session: AsyncSession,
    *,
    raw_token: str,
    now: datetime | None = None,
    touch: bool = True,
) -> Sandbox:
    """Resolve an active, non-expired sandbox by raw token (optionally touching last_seen_at)."""
    current_time = now or datetime.now(UTC)
    token_hash = hash_sandbox_token(raw_token)
    sandbox = await session.scalar(select(Sandbox).where(Sandbox.token_hash == token_hash))
    if sandbox is None:
        raise SandboxNotFoundError("Sandbox token not found.")
    if sandbox.status != SandboxStatus.ACTIVE.value or sandbox.expires_at <= current_time:
        raise SandboxExpiredError("Sandbox session has expired or is inactive.")
    if touch:
        sandbox.last_seen_at = current_time
        await session.flush()
    return sandbox
