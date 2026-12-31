"""Stdio entrypoint for AnomalyDesk read-only JSON-RPC 2.0 MCP (`python -m backend.app.mcp`)."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from collections.abc import Mapping
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from backend.app.config import Settings
from backend.app.db import build_async_engine, build_session_factory
from backend.app.mcp.protocol import McpProtocolServer
from backend.app.mcp.tools import McpToolExecutor

logger = logging.getLogger("anomalydesk.mcp")
MAX_MCP_LINE_BYTES = 262_144


def _read_bounded_stdin_line(max_bytes: int = MAX_MCP_LINE_BYTES) -> tuple[str, bool]:
    """Read one line from stdin capped at max_bytes; returns (line, exceeded_limit)."""
    line = sys.stdin.readline(max_bytes + 1)
    if not line:
        return "", False
    if len(line) > max_bytes and not line.endswith("\n"):
        # Drain the remainder of the oversized line without buffering it in memory
        while True:
            chunk = sys.stdin.readline(65_536)
            if not chunk or chunk.endswith("\n"):
                break
        return "", True
    return line, False


async def serve_stdio(settings: Settings | None = None) -> None:
    """Serve newline-delimited JSON-RPC 2.0 over stdin/stdout (logs strictly on stderr)."""
    cfg = settings or Settings()
    logging.basicConfig(
        stream=sys.stderr,
        level=getattr(logging, cfg.app_log_level),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    engine: AsyncEngine | None = None
    executor: McpToolExecutor | None = None

    async def _lazy_tool_dispatch(name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        nonlocal engine, executor
        if executor is None:
            engine = build_async_engine(cfg)
            factory: async_sessionmaker[AsyncSession] = build_session_factory(engine)
            executor = McpToolExecutor(factory, cfg)
        return await executor.execute(name, arguments)

    server = McpProtocolServer(_lazy_tool_dispatch)

    try:
        while True:
            raw_line, oversized = await asyncio.to_thread(_read_bounded_stdin_line)
            if oversized:
                err = json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {
                            "code": -32600,
                            "message": f"Request line exceeds {MAX_MCP_LINE_BYTES} bytes limit.",
                        },
                    },
                    ensure_ascii=False,
                )
                sys.stdout.write(err + "\n")
                sys.stdout.flush()
                continue
            if not raw_line:
                break
            response = await server.handle_line(raw_line)
            if response is not None:
                sys.stdout.write(response + "\n")
                sys.stdout.flush()
    finally:
        if engine is not None:
            await engine.dispose()


def main() -> None:
    asyncio.run(serve_stdio())


if __name__ == "__main__":
    main()
