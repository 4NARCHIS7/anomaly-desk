"""Zero-Redis SSE hub backed by one shared PostgreSQL 16 LISTEN/NOTIFY connection."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import uuid
from collections.abc import AsyncIterator

import psycopg

from backend.app.hitl.service import EVENT_CHANNEL

logger = logging.getLogger(__name__)
_CLOSE_SENTINEL = "__ANOMALYDESK_SSE_CLOSE__"


class SseCapacityError(Exception):
    """Raised when per-sandbox or global SSE connection limits are exceeded."""


def sqlalchemy_url_to_psycopg_dsn(url: str) -> str:
    """Convert SQLAlchemy psycopg URL (`postgresql+psycopg://...`) to libpq DSN."""
    if url.startswith("postgresql+psycopg://"):
        return "postgresql://" + url.removeprefix("postgresql+psycopg://")
    return url


def format_sse_frame(event_name: str, data_json: str, *, event_id: str | None = None) -> str:
    """Format one standards-compliant Server-Sent Events frame."""
    lines: list[str] = []
    if event_id is not None:
        lines.append(f"id: {event_id}")
    lines.append(f"event: {event_name}")
    for data_line in data_json.splitlines() or ["{}"]:
        lines.append(f"data: {data_line}")
    return "\n".join(lines) + "\n\n"


class SseHub:
    """Bounded per-sandbox SSE fan-out sharing a single PostgreSQL LISTEN connection."""

    def __init__(
        self,
        *,
        max_connections: int = 50,
        max_per_sandbox: int = 3,
        queue_maxsize: int = 64,
        keepalive_seconds: float = 15.0,
    ) -> None:
        self._max_connections = max_connections
        self._max_per_sandbox = max_per_sandbox
        self._queue_maxsize = queue_maxsize
        self.keepalive_seconds = keepalive_seconds
        self._subscribers: dict[uuid.UUID, set[asyncio.Queue[str]]] = {}
        self._total_connections = 0
        self._listener_task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._event_seq = 0

    @property
    def active_connections(self) -> int:
        return self._total_connections

    def can_subscribe(self, sandbox_id: uuid.UUID) -> bool:
        """Return True if neither global nor per-sandbox SSE connection caps would be exceeded."""
        if self._total_connections >= self._max_connections:
            return False
        bucket = self._subscribers.get(sandbox_id)
        return bucket is None or len(bucket) < self._max_per_sandbox

    def subscribe(self, sandbox_id: uuid.UUID) -> asyncio.Queue[str]:
        """Register a bounded queue for one sandbox SSE stream."""
        if self._total_connections >= self._max_connections:
            raise SseCapacityError("Global SSE connection limit reached.")
        bucket = self._subscribers.setdefault(sandbox_id, set())
        if len(bucket) >= self._max_per_sandbox:
            raise SseCapacityError("Per-sandbox SSE connection limit reached.")
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=self._queue_maxsize)
        bucket.add(queue)
        self._total_connections += 1
        return queue

    def unsubscribe(self, sandbox_id: uuid.UUID, queue: asyncio.Queue[str]) -> None:
        """Unregister a sandbox SSE stream queue cleanly."""
        bucket = self._subscribers.get(sandbox_id)
        if bucket is None or queue not in bucket:
            return
        bucket.discard(queue)
        self._total_connections = max(0, self._total_connections - 1)
        if not bucket:
            self._subscribers.pop(sandbox_id, None)

    def close_sandbox(self, sandbox_id: uuid.UUID) -> int:
        """Signal all active SSE queues for a deleted sandbox to close immediately."""
        bucket = self._subscribers.pop(sandbox_id, None)
        if not bucket:
            return 0
        closed = 0
        for queue in list(bucket):
            self._total_connections = max(0, self._total_connections - 1)
            if queue.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(_CLOSE_SENTINEL)
            closed += 1
        return closed

    def publish_raw(self, raw_payload: str) -> int:
        """Route a PG NOTIFY JSON payload strictly to subscribers of its owning sandbox_id."""
        try:
            envelope = json.loads(raw_payload)
        except ValueError:
            return 0
        if not isinstance(envelope, dict):
            return 0

        raw_sbx = envelope.get("sandbox_id")
        if not raw_sbx:
            return 0
        try:
            sandbox_id = uuid.UUID(str(raw_sbx))
        except ValueError:
            return 0

        bucket = self._subscribers.get(sandbox_id)
        if not bucket:
            return 0

        self._event_seq += 1
        event_name = str(envelope.get("event") or "message")
        frame = format_sse_frame(event_name, raw_payload, event_id=str(self._event_seq))

        delivered = 0
        for queue in list(bucket):
            if queue.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(frame)
                delivered += 1
        return delivered

    async def stream(
        self,
        sandbox_id: uuid.UUID,
        *,
        max_events: int | None = None,
    ) -> AsyncIterator[str]:
        """Yield SSE frames for one sandbox with periodic keepalive comments."""
        queue = self.subscribe(sandbox_id)
        emitted = 0
        try:
            ready_payload = json.dumps(
                {"event": "sse.connected", "sandbox_id": str(sandbox_id)},
                separators=(",", ":"),
            )
            yield format_sse_frame("sse.connected", ready_payload)
            emitted += 1
            if max_events is not None and emitted >= max_events:
                return

            while not self._stop_event.is_set():
                try:
                    frame = await asyncio.wait_for(queue.get(), timeout=self.keepalive_seconds)
                    if frame == _CLOSE_SENTINEL:
                        return
                    yield frame
                    emitted += 1
                    if max_events is not None and emitted >= max_events:
                        return
                except TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            self.unsubscribe(sandbox_id, queue)

    def start_pg_listener(self, database_url: str) -> None:
        """Start the single background PG LISTEN loop inside FastAPI lifespan."""
        if self._listener_task is not None and not self._listener_task.done():
            return
        self._stop_event.clear()
        dsn = sqlalchemy_url_to_psycopg_dsn(database_url)
        self._listener_task = asyncio.create_task(self._pg_listen_loop(dsn))

    async def stop(self) -> None:
        """Stop the background PG LISTEN task cleanly on app shutdown."""
        self._stop_event.set()
        if self._listener_task is not None:
            self._listener_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._listener_task
            self._listener_task = None

    async def _pg_listen_loop(self, dsn: str) -> None:
        backoff = 1.0
        while not self._stop_event.is_set():
            try:
                async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
                    await conn.execute(f"LISTEN {EVENT_CHANNEL}")
                    backoff = 1.0
                    logger.info("SSE hub listening on PostgreSQL channel %r", EVENT_CHANNEL)
                    while not self._stop_event.is_set() and not conn.broken:
                        gen = conn.notifies(timeout=2.0)
                        async for notify in gen:
                            if self._stop_event.is_set():
                                break
                            self.publish_raw(notify.payload)
                            if self._stop_event.is_set():
                                break
                    if conn.broken and not self._stop_event.is_set():
                        raise psycopg.OperationalError("PostgreSQL LISTEN connection broken")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "PG LISTEN loop interrupted (%s); reconnecting in %.1fs", exc, backoff
                )
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
                backoff = min(backoff * 2.0, 15.0)
