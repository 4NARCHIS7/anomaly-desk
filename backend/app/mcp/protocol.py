"""Pure Python stdlib JSON-RPC 2.0 protocol handler for AnomalyDesk stdio MCP server."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from backend.app import APP_VERSION
from backend.app.mcp.tools import TOOL_DEFINITIONS, McpToolError

MCP_PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "anomalydesk-mcp"

ToolHandler = Callable[[str, Mapping[str, Any]], Awaitable[dict[str, Any]]]


def jsonrpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def jsonrpc_error(
    req_id: Any,
    code: int,
    message: str,
    *,
    data: Any = None,
) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


class McpProtocolServer:
    """Stateless JSON-RPC 2.0 dispatcher implementing MCP initialize, ping, tools/list & call."""

    def __init__(self, tool_handler: ToolHandler) -> None:
        self._tool_handler = tool_handler
        self._tool_names = {t["name"] for t in TOOL_DEFINITIONS}

    async def handle_line(self, raw_line: str) -> str | None:
        """Parse one JSON-RPC line and return serialized response (or None for notifications)."""
        stripped = raw_line.strip()
        if not stripped:
            return None
        try:
            message = json.loads(stripped)
        except ValueError as exc:
            return json.dumps(
                jsonrpc_error(None, -32700, f"Parse error: {exc}"),
                ensure_ascii=False,
            )

        if not isinstance(message, dict):
            return json.dumps(
                jsonrpc_error(None, -32600, "Invalid Request: expected JSON object."),
                ensure_ascii=False,
            )

        response = await self.handle_message(message)
        if response is None:
            return None
        return json.dumps(response, ensure_ascii=False)

    async def handle_message(self, message: Mapping[str, Any]) -> dict[str, Any] | None:
        """Dispatch a single decoded JSON-RPC 2.0 request or notification."""
        if message.get("jsonrpc") != "2.0":
            return jsonrpc_error(
                message.get("id"),
                -32600,
                "Invalid Request: jsonrpc must be '2.0'.",
            )

        method = message.get("method")
        if not isinstance(method, str) or not method:
            return jsonrpc_error(
                message.get("id"),
                -32600,
                "Invalid Request: missing method.",
            )

        is_notification = "id" not in message
        req_id = message.get("id")
        params = message.get("params")
        if params is None:
            params_dict: Mapping[str, Any] = {}
        elif isinstance(params, Mapping):
            params_dict = params
        else:
            if is_notification:
                return None
            return jsonrpc_error(req_id, -32602, "Invalid params: expected object.")

        if method == "notifications/initialized":
            return None

        if method == "initialize":
            if is_notification:
                return None
            return jsonrpc_result(
                req_id,
                {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {
                        "name": SERVER_NAME,
                        "version": APP_VERSION,
                    },
                },
            )

        if method == "ping":
            if is_notification:
                return None
            return jsonrpc_result(req_id, {})

        if method == "tools/list":
            if is_notification:
                return None
            return jsonrpc_result(req_id, {"tools": TOOL_DEFINITIONS})

        if method == "tools/call":
            if is_notification:
                return None
            name = params_dict.get("name")
            raw_arguments = params_dict.get("arguments")
            arguments = {} if raw_arguments is None else raw_arguments
            if not isinstance(name, str) or not isinstance(arguments, Mapping):
                return jsonrpc_error(
                    req_id,
                    -32602,
                    "Invalid params: 'name' (str) and 'arguments' (object) required.",
                )
            if name not in self._tool_names:
                return jsonrpc_error(req_id, -32601, f"Unknown tool: {name!r}")

            try:
                result = await self._tool_handler(name, arguments)
            except McpToolError as exc:
                return jsonrpc_result(
                    req_id,
                    {
                        "content": [{"type": "text", "text": str(exc)}],
                        "isError": True,
                    },
                )
            except Exception as exc:
                return jsonrpc_result(
                    req_id,
                    {
                        "content": [{"type": "text", "text": f"Tool execution error: {exc}"}],
                        "isError": True,
                    },
                )

            return jsonrpc_result(
                req_id,
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(result, ensure_ascii=False),
                        }
                    ],
                    "structuredContent": result,
                    "isError": False,
                },
            )

        if is_notification:
            return None
        return jsonrpc_error(req_id, -32601, f"Method not found: {method!r}")
