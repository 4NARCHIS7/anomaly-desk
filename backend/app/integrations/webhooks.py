"""SSRF-safe HMAC-SHA256 Webhook Inspector (local sink) & allowlisted self-hosted delivery."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import socket
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import Settings
from backend.app.domain.enums import (
    WebhookDeliveryStatus,
    WebhookInspectorMode,
    WebhookTargetMode,
)
from backend.app.hitl.service import emit_realtime_event
from backend.app.models import OutboxJob, Sandbox, WebhookDelivery
from backend.app.worker.runner import NonRetryableJobError, RetryableJobError

SIGNATURE_HEADER = "X-AnomalyDesk-Signature"
TIMESTAMP_HEADER = "X-AnomalyDesk-Timestamp"
IDEMPOTENCY_HEADER = "X-AnomalyDesk-Idempotency-Key"
EVENT_HEADER = "X-AnomalyDesk-Event"

DnsResolver = Callable[[str, int], list[str]]


class WebhookSecurityError(NonRetryableJobError):
    """Raised when an outbound webhook violates allowlist, scheme, redirect, or private-IP rules."""


def canonical_webhook_body(payload: dict[str, Any]) -> bytes:
    """Serialize webhook JSON payload deterministically for HMAC signing."""
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def sign_webhook_payload(*, secret: str, timestamp: int, body_bytes: bytes) -> str:
    """Compute `sha256=<hex>` HMAC-SHA256 signature over `<timestamp>.<body>`."""
    signed_input = f"{timestamp}.".encode() + body_bytes
    digest = hmac.new(secret.encode("utf-8"), signed_input, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_webhook_signature(
    *,
    secret: str,
    timestamp: int,
    body_bytes: bytes,
    signature_header: str,
) -> bool:
    """Verify HMAC-SHA256 webhook signature in constant time."""
    expected = sign_webhook_payload(secret=secret, timestamp=timestamp, body_bytes=body_bytes)
    return hmac.compare_digest(expected, signature_header.strip())


def is_forbidden_ip(ip_str: str) -> bool:
    """Return True if an IPv4/IPv6 address (including IPv4-mapped IPv6) is non-global/unsafe."""
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return True

    candidates: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [addr]
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        candidates.append(addr.ipv4_mapped)

    for candidate in candidates:
        if (
            candidate.is_private
            or candidate.is_loopback
            or candidate.is_link_local
            or candidate.is_multicast
            or candidate.is_reserved
            or candidate.is_unspecified
            or not candidate.is_global
        ):
            return True
    return False


def _default_dns_resolver(hostname: str, port: int) -> list[str]:
    """Resolve all A/AAAA IP strings for hostname via OS DNS."""
    infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    ips: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr:
            ip = str(sockaddr[0])
            if ip not in ips:
                ips.append(ip)
    return ips


def validate_allowlisted_url(
    url: str,
    *,
    allowed_hosts: tuple[str, ...],
    allow_http: bool = False,
    resolver: DnsResolver | None = None,
) -> tuple[str, list[str]]:
    """Enforce strict allowlist + HTTPS + port {443} + no-control-chars + DNS IP blocking."""
    if not allowed_hosts:
        raise WebhookSecurityError(
            "Outbound webhooks are disabled (WEBHOOK_ALLOWED_HOSTS is empty); "
            "use local inspector_sink."
        )

    if any(ord(ch) < 32 or ord(ch) == 127 for ch in url):
        raise WebhookSecurityError("Webhook URL contains forbidden control characters.")

    cleaned_url = url.strip()
    if not cleaned_url or any(ch.isspace() for ch in cleaned_url):
        raise WebhookSecurityError("Webhook URL contains forbidden whitespace.")

    parsed = urlsplit(cleaned_url)
    scheme = parsed.scheme.lower()
    allowed_schemes = ("https", "http") if allow_http else ("https",)
    if scheme not in allowed_schemes:
        raise WebhookSecurityError(f"Disallowed webhook URL scheme: {scheme!r}.")
    if parsed.username is not None or parsed.password is not None:
        raise WebhookSecurityError("Webhook URLs with embedded credentials are forbidden.")

    raw_host = parsed.hostname
    if not raw_host:
        raise WebhookSecurityError("Webhook URL is missing a hostname.")
    hostname = raw_host.rstrip(".").lower()

    # Exact case-insensitive host match (no wildcard or suffix bypasses)
    normalized_allowlist = {h.rstrip(".").lower() for h in allowed_hosts if h.strip()}
    if hostname not in normalized_allowlist:
        raise WebhookSecurityError(
            f"Webhook host {hostname!r} is not in WEBHOOK_ALLOWED_HOSTS allowlist."
        )

    try:
        parsed_port = parsed.port
    except ValueError as exc:
        raise WebhookSecurityError(f"Invalid webhook port in URL: {exc}") from exc

    port = parsed_port if parsed_port is not None else (443 if scheme == "https" else 80)
    allowed_ports = (443, 80) if allow_http else (443,)
    if port not in allowed_ports:
        raise WebhookSecurityError(
            f"Disallowed webhook port {port}; allowed ports: {allowed_ports}."
        )

    # Reject direct literal non-public IPs immediately before DNS
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        if is_forbidden_ip(hostname):
            raise WebhookSecurityError(f"SSRF blocked: forbidden IP literal {hostname!r}.")

    resolve_fn = resolver or _default_dns_resolver
    try:
        resolved_ips = resolve_fn(hostname, port)
    except OSError as exc:
        raise WebhookSecurityError(f"DNS resolution failed for {hostname!r}: {exc}") from exc

    if not resolved_ips:
        raise WebhookSecurityError(f"DNS returned zero IP addresses for {hostname!r}.")

    for ip in resolved_ips:
        if is_forbidden_ip(ip):
            raise WebhookSecurityError(
                f"SSRF blocked: {hostname!r} resolved to forbidden IP {ip!r}."
            )

    return cleaned_url, resolved_ips


async def validate_allowlisted_url_async(
    url: str,
    *,
    allowed_hosts: tuple[str, ...],
    allow_http: bool = False,
    resolver: DnsResolver | None = None,
    dns_timeout_seconds: float = 3.0,
) -> tuple[str, list[str]]:
    """Async wrapper running OS DNS lookup off the event loop with a hard timeout."""
    resolve_fn = resolver or _default_dns_resolver

    # Pre-validate scheme/host/port/controls before spawning DNS thread
    def _precheck_and_resolve() -> tuple[str, list[str]]:
        return validate_allowlisted_url(
            url,
            allowed_hosts=allowed_hosts,
            allow_http=allow_http,
            resolver=resolve_fn,
        )

    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_precheck_and_resolve),
            timeout=dns_timeout_seconds,
        )
    except TimeoutError as exc:
        raise WebhookSecurityError(
            f"DNS resolution timed out after {dns_timeout_seconds:.1f}s."
        ) from exc


def _build_pinned_request_target(validated_url: str, pinned_ip: str) -> tuple[str, str, str]:
    """Rewrite URL authority to validated IP while returning original Host & TLS SNI hostname."""
    parsed = urlsplit(validated_url)
    scheme = parsed.scheme.lower()
    hostname = (parsed.hostname or "").rstrip(".").lower()
    default_port = 443 if scheme == "https" else 80
    port = parsed.port if parsed.port is not None else default_port
    host_literal = f"[{pinned_ip}]" if ":" in pinned_ip else pinned_ip
    pinned_netloc = f"{host_literal}:{port}"
    pinned_url = urlunsplit((scheme, pinned_netloc, parsed.path, parsed.query, ""))
    host_header = hostname if port == default_port else f"{hostname}:{port}"
    return pinned_url, host_header, hostname


def _parse_optional_uuid(raw: Any) -> uuid.UUID | None:
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw))
    except ValueError:
        return None


async def deliver_webhook_job(
    session: AsyncSession,
    job: OutboxJob,
    settings: Settings,
    *,
    http_client: httpx.AsyncClient | None = None,
    resolver: DnsResolver | None = None,
    now: datetime | None = None,
) -> None:
    """Outbox handler for `webhook.deliver`: signs payload with HMAC-SHA256 & enforces SSRF guard.

    Failed/blocked attempts commit their WebhookDelivery audit row BEFORE raising so every
    attempt remains visible in the Webhook Inspector and runtime status feed.
    """
    current_time = now or datetime.now(UTC)
    payload: dict[str, Any] = dict(job.payload_json or {})
    target_mode_raw = str(payload.get("target_mode") or WebhookTargetMode.INSPECTOR_SINK.value)
    destination = str(payload.get("destination") or "inspector://local-sink")[:255]
    event_type = str(payload.get("event_type") or "anomaly.updated")[:64]
    anomaly_id = _parse_optional_uuid(payload.get("anomaly_id"))
    attempt_num = max(1, job.attempts)

    body_bytes = canonical_webhook_body(payload)
    ts = int(current_time.timestamp())
    signature = sign_webhook_payload(
        secret=settings.webhook_hmac_secret.get_secret_value(),
        timestamp=ts,
        body_bytes=body_bytes,
    )
    headers = {
        SIGNATURE_HEADER: signature,
        TIMESTAMP_HEADER: str(ts),
        IDEMPOTENCY_HEADER: job.idempotency_key,
        EVENT_HEADER: event_type,
        "Content-Type": "application/json",
    }

    if target_mode_raw == WebhookTargetMode.INSPECTOR_SINK.value:
        sim_mode = WebhookInspectorMode.NORMAL
        if job.sandbox_id is not None:
            mode_val = await session.scalar(
                select(Sandbox.webhook_inspector_mode).where(Sandbox.id == job.sandbox_id)
            )
            if mode_val is not None:
                sim_mode = WebhookInspectorMode(mode_val)

        if sim_mode == WebhookInspectorMode.NORMAL:
            delivery = WebhookDelivery(
                id=uuid.uuid4(),
                sandbox_id=job.sandbox_id,
                outbox_job_id=job.id,
                anomaly_id=anomaly_id,
                target_mode=WebhookTargetMode.INSPECTOR_SINK.value,
                destination=destination,
                event_type=event_type,
                signature_hmac_sha256=signature,
                request_payload=payload,
                http_status=200,
                response_excerpt='{"ok":true,"sink":"inspector"}',
                attempt_number=attempt_num,
                status=WebhookDeliveryStatus.DELIVERED.value,
                created_at=current_time,
            )
            session.add(delivery)
            await session.flush()
            if job.sandbox_id is not None:
                await emit_realtime_event(
                    session,
                    sandbox_id=job.sandbox_id,
                    event_type="webhook.delivery",
                    payload={
                        "delivery_id": str(delivery.id),
                        "status": delivery.status,
                        "http_status": 200,
                        "event_type": event_type,
                        "attempt_number": attempt_num,
                    },
                )
            return

        if sim_mode == WebhookInspectorMode.FAIL_500:
            delivery = WebhookDelivery(
                id=uuid.uuid4(),
                sandbox_id=job.sandbox_id,
                outbox_job_id=job.id,
                anomaly_id=anomaly_id,
                target_mode=WebhookTargetMode.INSPECTOR_SINK.value,
                destination=destination,
                event_type=event_type,
                signature_hmac_sha256=signature,
                request_payload=payload,
                http_status=500,
                response_excerpt='{"ok":false,"error":"Симуляция HTTP 500 от локального sink"}',
                attempt_number=attempt_num,
                status=WebhookDeliveryStatus.FAILED.value,
                created_at=current_time,
            )
            session.add(delivery)
            if job.sandbox_id is not None:
                await emit_realtime_event(
                    session,
                    sandbox_id=job.sandbox_id,
                    event_type="webhook.delivery",
                    payload={
                        "delivery_id": str(delivery.id),
                        "status": delivery.status,
                        "http_status": 500,
                        "event_type": event_type,
                        "attempt_number": attempt_num,
                    },
                )
            await session.commit()
            raise RetryableJobError("Симуляция HTTP 500 от локального sink.")

        # sim_mode == WebhookInspectorMode.TIMEOUT
        delivery = WebhookDelivery(
            id=uuid.uuid4(),
            sandbox_id=job.sandbox_id,
            outbox_job_id=job.id,
            anomaly_id=anomaly_id,
            target_mode=WebhookTargetMode.INSPECTOR_SINK.value,
            destination=destination,
            event_type=event_type,
            signature_hmac_sha256=signature,
            request_payload=payload,
            http_status=None,
            response_excerpt="Симуляция таймаута локального sink (5,0 сек).",
            attempt_number=attempt_num,
            status=WebhookDeliveryStatus.FAILED.value,
            created_at=current_time,
        )
        session.add(delivery)
        if job.sandbox_id is not None:
            await emit_realtime_event(
                session,
                sandbox_id=job.sandbox_id,
                event_type="webhook.delivery",
                payload={
                    "delivery_id": str(delivery.id),
                    "status": delivery.status,
                    "http_status": None,
                    "event_type": event_type,
                    "attempt_number": attempt_num,
                },
            )
        await session.commit()
        raise RetryableJobError("Симуляция таймаута локального sink.")

    if target_mode_raw != WebhookTargetMode.ALLOWLISTED_HOST.value:
        raise WebhookSecurityError(f"Unsupported webhook target_mode: {target_mode_raw!r}.")

    # Self-hosted allowlisted_host mode: strict SSRF + async DNS timeout + IP pinning
    try:
        validated_url, resolved_ips = await validate_allowlisted_url_async(
            destination,
            allowed_hosts=settings.allowed_webhook_host_list,
            allow_http=settings.app_env == "test",
            resolver=resolver,
        )
    except WebhookSecurityError as exc:
        blocked_delivery = WebhookDelivery(
            id=uuid.uuid4(),
            sandbox_id=job.sandbox_id,
            outbox_job_id=job.id,
            anomaly_id=anomaly_id,
            target_mode=WebhookTargetMode.ALLOWLISTED_HOST.value,
            destination=destination,
            event_type=event_type,
            signature_hmac_sha256=signature,
            request_payload=payload,
            http_status=None,
            response_excerpt=f"SSRF_BLOCKED: {exc}"[:500],
            attempt_number=attempt_num,
            status=WebhookDeliveryStatus.DLQ.value,
            created_at=current_time,
        )
        session.add(blocked_delivery)
        await session.commit()
        raise

    pinned_url, host_header, sni_hostname = _build_pinned_request_target(
        validated_url, resolved_ips[0]
    )
    pinned_headers = {**headers, "Host": host_header}
    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(follow_redirects=False, timeout=5.0)
    try:
        resp = await client.post(
            pinned_url,
            content=body_bytes,
            headers=pinned_headers,
            extensions={"sni_hostname": sni_hostname},
            follow_redirects=False,
        )
    except (httpx.TimeoutException, httpx.HTTPError) as exc:
        failed_delivery = WebhookDelivery(
            id=uuid.uuid4(),
            sandbox_id=job.sandbox_id,
            outbox_job_id=job.id,
            anomaly_id=anomaly_id,
            target_mode=WebhookTargetMode.ALLOWLISTED_HOST.value,
            destination=destination,
            event_type=event_type,
            signature_hmac_sha256=signature,
            request_payload=payload,
            http_status=None,
            response_excerpt=f"Transport error: {exc}"[:500],
            attempt_number=attempt_num,
            status=WebhookDeliveryStatus.FAILED.value,
            created_at=current_time,
        )
        session.add(failed_delivery)
        await session.commit()
        raise RetryableJobError(f"Webhook HTTP error: {exc}") from exc
    finally:
        if owns_client:
            await client.aclose()

    if 300 <= resp.status_code < 400:
        redir_delivery = WebhookDelivery(
            id=uuid.uuid4(),
            sandbox_id=job.sandbox_id,
            outbox_job_id=job.id,
            anomaly_id=anomaly_id,
            target_mode=WebhookTargetMode.ALLOWLISTED_HOST.value,
            destination=destination,
            event_type=event_type,
            signature_hmac_sha256=signature,
            request_payload=payload,
            http_status=resp.status_code,
            response_excerpt="SSRF_BLOCKED: HTTP redirects are forbidden (follow_redirects=False).",
            attempt_number=attempt_num,
            status=WebhookDeliveryStatus.DLQ.value,
            created_at=current_time,
        )
        session.add(redir_delivery)
        await session.commit()
        raise WebhookSecurityError(
            f"HTTP redirect ({resp.status_code}) blocked for outbound webhook."
        )

    excerpt = resp.text[:500] if resp.text else f"HTTP {resp.status_code}"
    if 200 <= resp.status_code < 300:
        ok_delivery = WebhookDelivery(
            id=uuid.uuid4(),
            sandbox_id=job.sandbox_id,
            outbox_job_id=job.id,
            anomaly_id=anomaly_id,
            target_mode=WebhookTargetMode.ALLOWLISTED_HOST.value,
            destination=destination,
            event_type=event_type,
            signature_hmac_sha256=signature,
            request_payload=payload,
            http_status=resp.status_code,
            response_excerpt=excerpt,
            attempt_number=attempt_num,
            status=WebhookDeliveryStatus.DELIVERED.value,
            created_at=current_time,
        )
        session.add(ok_delivery)
        await session.flush()
        return

    err_delivery = WebhookDelivery(
        id=uuid.uuid4(),
        sandbox_id=job.sandbox_id,
        outbox_job_id=job.id,
        anomaly_id=anomaly_id,
        target_mode=WebhookTargetMode.ALLOWLISTED_HOST.value,
        destination=destination,
        event_type=event_type,
        signature_hmac_sha256=signature,
        request_payload=payload,
        http_status=resp.status_code,
        response_excerpt=excerpt,
        attempt_number=attempt_num,
        status=WebhookDeliveryStatus.FAILED.value,
        created_at=current_time,
    )
    session.add(err_delivery)
    await session.commit()
    raise RetryableJobError(f"Webhook destination returned HTTP {resp.status_code}.")
