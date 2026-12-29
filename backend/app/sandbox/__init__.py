"""Copy-on-Write visitor sandbox lifecycle, quotas, CTE merger, and TTL GC."""

from backend.app.sandbox.cow import build_effective_daily_ops_cte, fetch_effective_daily_ops
from backend.app.sandbox.gc import purge_expired_sandboxes
from backend.app.sandbox.manager import (
    CreatedSandbox,
    SandboxExpiredError,
    SandboxNotFoundError,
    SandboxQuotaError,
    create_sandbox,
    get_active_sandbox_by_token,
    hash_client_ip,
    hash_sandbox_token,
)

__all__ = [
    "CreatedSandbox",
    "SandboxExpiredError",
    "SandboxNotFoundError",
    "SandboxQuotaError",
    "build_effective_daily_ops_cte",
    "create_sandbox",
    "fetch_effective_daily_ops",
    "get_active_sandbox_by_token",
    "hash_client_ip",
    "hash_sandbox_token",
    "purge_expired_sandboxes",
]
