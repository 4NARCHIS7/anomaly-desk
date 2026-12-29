#!/usr/bin/env python3
"""Antigravity PreToolUse guard for run_command: blocks secret leaks and unsafe ops."""

from __future__ import annotations

import json
import re
import sys

BLOCK_RULES: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"\bgit\s+add\b[^\n]*(?:\s|^)\.env(?:\.local|\.prod)?(?:\s|$)"),
        "Blocked: never stage .env files containing secrets (only .env.example is tracked).",
    ),
    (
        re.compile(r"\bgit\s+push\b[^\n]*(?:--force\b|-f\b)"),
        "Blocked: force-push is forbidden on AnomalyDesk.",
    ),
    (
        re.compile(r"\bgit\s+reset\s+--hard\b"),
        "Blocked: destructive git reset --hard requires explicit user action.",
    ),
    (
        re.compile(r"rm\s+-rf\s+/(?:\s|$)"),
        "Blocked: destructive root rm -rf command.",
    ),
    (
        re.compile(r"\b(?:sk-or-v1-|sk-[A-Za-z0-9]{24,}|ghp_[A-Za-z0-9]{20,})\b"),
        "Blocked: potential hardcoded API key/token detected in shell command.",
    ),
    (
        re.compile(r"meeting[-_]?copilot", re.IGNORECASE),
        "Blocked: never inspect, modify, or restart the neighboring Meeting Copilot deployment.",
    ),
]


def main() -> None:
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        print(json.dumps({"decision": "allow"}))
        return

    tool_call = payload.get("toolCall") or {}
    args = tool_call.get("args") or {}
    command = str(args.get("CommandLine") or "")

    for pattern, reason in BLOCK_RULES:
        if pattern.search(command):
            print(json.dumps({"decision": "deny", "reason": reason}, ensure_ascii=False))
            return

    print(json.dumps({"decision": "allow"}))


if __name__ == "__main__":
    main()
