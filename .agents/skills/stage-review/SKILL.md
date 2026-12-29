---
name: stage-review
description: >-
  End-of-stage quality, security, and documentation gate for AnomalyDesk. Use
  before marking any Stage (0-5) complete and committing final stage updates.
---

# Stage Review & Completion Gate

Run this checklist before declaring a stage done.

## Steps

1. **Quality Gates:**
   ```bash
   make check
   ```
   All four gates (`ruff check`, `ruff format --check`, `mypy`, `pytest`) must pass with zero errors.
2. **VETO & Secrets Audit:**
   - Verify `.env` is untracked and no API keys/tokens appear in `git diff` or tracked files.
   - Verify no banned libraries (`pandas`, `scipy`, `celery`, `redis`) or `FLOAT` money columns crept in.
   - Verify no external CDN URLs exist in frontend files (Stage 5+).
3. **Commit Hygiene:**
   - Review `git log -n 10 --oneline` — commits must be small, logical, and follow conventional prefixes (`chore:`, `docs:`, `feat:`, `fix:`, `test:`, `ci:`).
4. **Update Project Memory:**
   - Mark completed deliverables and commit SHAs in `docs/PROGRESS.md`.
   - Add user-visible changes to `CHANGELOG.md` under `[Unreleased]`.
   - Update `AUDIT.md` if security controls or threat boundaries changed.
   - Run the `session-handoff` skill to write `docs/HANDOFF.md` for the next stage.
