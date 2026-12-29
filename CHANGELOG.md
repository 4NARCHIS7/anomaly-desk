# Changelog

All notable changes to **AnomalyDesk** are documented in this file.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added
- Spec-driven repository foundation: `AGENTS.md`, `CLAUDE.md`, `.agents/` workspace skills (`session-handoff`, `stage-review`), and lifecycle hooks (`SessionStart` handoff briefing, `PreToolUse` secrets/safety guard).
- Architecture Decision Records: `ADR-0001` (core stack, `SKIP LOCKED` Outbox, CoW sandbox, 7 GB VPS budget) and `ADR-0002` (0% LLM calculations, Additive Waterfall + Shapley, 6 RF invariants, `FactLedger` + `{{F_id}}` Fail-Closed Verifier).
- Project tracking & governance templates: `docs/PROGRESS.md`, `docs/HANDOFF.md`, `AUDIT.md`.
