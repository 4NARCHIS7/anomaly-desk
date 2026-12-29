"""Read-only stdio JSON-RPC 2.0 MCP server for AnomalyDesk."""

from backend.app.mcp.protocol import MCP_PROTOCOL_VERSION, McpProtocolServer
from backend.app.mcp.tools import (
    TOOL_DEFINITIONS,
    McpToolError,
    McpToolExecutor,
    mark_evidence_untrusted_text,
    run_in_read_only_tx,
)

__all__ = [
    "MCP_PROTOCOL_VERSION",
    "TOOL_DEFINITIONS",
    "McpProtocolServer",
    "McpToolError",
    "McpToolExecutor",
    "mark_evidence_untrusted_text",
    "run_in_read_only_tx",
]
