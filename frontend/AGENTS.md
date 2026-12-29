# frontend/AGENTS.md — AnomalyDesk Frontend Constitution

Inherits all rules from root `AGENTS.md`, `docs/decisions/ADR-0001-architecture-and-vps-budget.md`, `docs/decisions/ADR-0002-deterministic-math-and-fact-ledger.md`, and `docs/specs/stage-5.md`.

## Quick Commands
```bash
export PATH="$HOME/.local/bin:$PATH"
cd frontend
npm ci                        # Clean reproducible install
npm run gen:api               # Regenerate src/api/schema.d.ts from backend.app.main:app
npm run typecheck             # tsc --noEmit (strict, zero any)
npm run build                 # Vite production build -> dist/
npm run check:bundle          # Enforce <= 120 KB JS+CSS gzip & 0 external CDN/asset URLs
```

## Non-Negotiable Frontend Rules
1. **Strictly 3 Screens:** `Инциденты и расследование`, `Песочница и CSV`, `Eval & Runtime`. No extra pages, settings panels, or login walls.
2. **Zero External CDNs (RF without VPN):** Every font (`.woff2`), style, script, and icon is self-hosted in `dist/`. Never reference Google Fonts, CDNJS, jsDelivr, unpkg, or external image hosts. Only explicit user navigation links (e.g. `https://t.me/...`) are permitted.
3. **Bundle Gate (`<= 120 KB` JS+CSS gzip):** Keep runtime dependencies minimal (`react` + `react-dom` only). Use custom typed Inline SVG for timeseries, Waterfall, Shapley, and icons.
4. **Zero `any` & OpenAPI Single Source of Truth:** All backend DTOs come from `src/api/schema.d.ts` generated via `openapi-typescript`.
5. **Decimal-Safe Money Display:** Backend sends monetary amounts as exact `Decimal` strings (zero `FLOAT` in OpenAPI). Format and compare RUB amounts via string/`BigInt` helpers in `src/lib/format.ts` (`tabular-nums` CSS); never compute financial totals with floating-point JS math.
6. **Lazy CoW Sandbox:** Never call `POST /api/v1/sandboxes` on mount or read-only tab switches. Create a sandbox lazily only on the first mutating action (HITL action, anomaly simulation, CSV upload, webhook mode/test-ping).
7. **Desktop (`1440px`) + Mobile (`360px`):** Zero horizontal overflow at `360px`; wide tables collapse into cards; investigation detail uses a right drawer on desktop and a bottom-sheet on mobile.
8. **Zero Raw HTML Injection:** Render `FactLedger` `{{F_id}}`, quote `{{Q_id}}`, and untrusted Russian buyer reviews strictly as React text nodes (never `dangerouslySetInnerHTML`).
