---
name: session-handoff
description: >-
  Write a crisp, single-page docs/HANDOFF.md checkpoint before ending a chat,
  switching stages, or when context approaches ~65%. Use whenever wrapping up a
  session or handing work to a fresh agent chat.
---

# Session Handoff Runbook

Serialize exact working state into `docs/HANDOFF.md` so the next fresh chat can resume immediately without relying on lossy chat compaction.

## Steps

1. Inspect repository state:
   ```bash
   git status -sb && git log -n 5 --oneline
   ```
2. Run verification if code changed:
   ```bash
   make check
   ```
3. Overwrite `docs/HANDOFF.md` keeping it **strictly under 60 lines** with this exact structure:
   - **Metadata:** Stage, branch, HEAD commit SHA, working tree status (`clean` or modified files).
   - **Where We Left Off:** 2–3 crisp bullets on current status and verified checks.
   - **Done / Remaining in Current Stage:** compact checklist.
   - **Decisions Not To Reopen:** key ADRs/constraints locked in this session.
   - **Blockers / Known Gaps:** exact failing test, missing tool, or deferred item (or `None`).
   - **Immediate Next Step:** exact first command/file for the fresh chat to execute.
4. Verify `docs/HANDOFF.md`:
   - Contains **repo-relative paths only** (no `/Users/...` absolute paths).
   - Contains **zero secrets, tokens, or credentials**.
   - Fits on one page (≤ 60 lines).
5. Commit the updated `docs/HANDOFF.md` (if the working tree is otherwise clean) before telling the user to open a fresh chat.
