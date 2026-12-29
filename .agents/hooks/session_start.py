#!/usr/bin/env python3
"""Antigravity SessionStart hook: injects concise handoff and git status."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


def _run_git(cwd: Path, args: list[str]) -> str:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
    except OSError:
        return ""
    return ""


def main() -> None:
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        print("{}")
        return

    cwd_raw = payload.get("cwd") or "."
    cwd = Path(cwd_raw)

    parts: list[str] = ["[AnomalyDesk SessionStart Briefing]"]

    git_status = _run_git(cwd, ["status", "-sb"])
    if git_status:
        parts.append("Git status:\n" + "\n".join(git_status.splitlines()[:10]))

    git_log = _run_git(cwd, ["log", "-n", "5", "--oneline"])
    if git_log:
        parts.append("Recent commits:\n" + git_log)

    handoff_path = cwd / "docs" / "HANDOFF.md"
    if handoff_path.is_file():
        lines = handoff_path.read_text(encoding="utf-8", errors="replace").splitlines()
        excerpt = "\n".join(lines[:45])
        parts.append("docs/HANDOFF.md:\n" + excerpt)
    else:
        parts.append("docs/HANDOFF.md not found yet.")

    result = {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": "\n\n".join(parts),
                }
            }
        ]
    }
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
