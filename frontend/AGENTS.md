# frontend/AGENTS.md — AnomalyDesk Frontend Constitution

Inherits all rules from root `AGENTS.md`, `docs/decisions/ADR-0001-architecture-and-vps-budget.md`, `docs/decisions/ADR-0002-deterministic-math-and-fact-ledger.md`, `docs/specs/stage-5.md`, and `docs/specs/ui-redesign.md`.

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

## Design System: Mineral Ledger (`docs/specs/ui-redesign.md`)
- **Canvas & flat sheets:** `#F4F3EF` canvas, `#FFFFFF` flat sheets (**0 shadows**), `#ECEAE3` recessed surface, `gap-px` hairline grid `#E2E0D8` / strong `#C9C6BC`.
- **Ink & single accent:** `#141413` ink, `#52504A` secondary, `#78756D` muted; single accent petrol `#0D4F55`; accounting semantics `#1F6E43` (gain), `#B42318` (loss/critical), `#9A5B13` (warning/estimate).
- **Hard bans:** Never use `#4F46E5` indigo, `IconSparkles` (`✨`), purple chart gradients, nested shadow boxes, rainbow pastel channel pills, or neon `bg-emerald-500`.
- **Typography:** Money (`₽`) strictly in `Inter tabular-nums`. `JetBrains Mono` strictly for `F_id`, `Q_id`, `INV-*`, SKU, SQL, HMAC, `alembic_revision`, and CoW diffs.
- **Focus & mobile:** Calm `#0D4F55` focus ring; `inset` focus ring inside fixed bottom navigation. Touch targets `>= 44×44px` below `768px`.

## Non-Negotiable Frontend Rules
1. **Strictly 3 Screens:** `Инциденты`, `Песочница`, `Eval & Runtime`. No extra pages, settings panels, or login walls.
2. **Zero External CDNs (RF without VPN):** Every font (`.woff2`, incl. tiny `₽`/`№`/`−`/`×` symbols subset), style, script, and icon is self-hosted in `dist/`. Only explicit user navigation links (e.g. `https://t.me/...`) are permitted.
3. **Bundle Gate (`<= 120 KB` JS+CSS gzip):** Target `103–106 KB` gzip using semantic `@layer components` classes in `src/styles/app.css`. Runtime deps: `react` + `react-dom` only. Custom typed Inline SVG (`ResizeObserver` 1:1 CSS px charts, stepped Waterfall, `shrink-0` icons).
4. **Zero `any` & OpenAPI Single Source of Truth:** All backend DTOs come from `src/api/schema.d.ts` generated via `openapi-typescript`.
5. **Decimal-Safe Money Display:** Backend sends monetary amounts as exact `Decimal` strings (zero `FLOAT` in OpenAPI). Format and sum RUB amounts via string/`BigInt` helpers in `src/lib/format.ts`; never compute financial totals with floating-point JS math.
6. **Lazy CoW Sandbox:** Never call `POST /api/v1/sandboxes` on mount or read-only tab switches. Create a sandbox lazily only on the first mutating action.
7. **Desktop (`1440px`), Laptop (`1024px`), Mobile (`360px`):** Zero horizontal overflow; `min-h-12` non-overflowing header at `1024px`; `10–11px` SVG axis labels even at `360px`; right drawer on desktop and full-height bottom-sheet on mobile.
8. **Zero Raw HTML Injection:** Render `FactLedger` `{{F_id}}`, quote `{{Q_id}}`, and untrusted Russian buyer reviews strictly as React text nodes (never `dangerouslySetInnerHTML`).
9. **Authentic Telegram Night Preview:** HITL preview uses Telegram Night palette (`#0E1621` canvas, `#17212B` header, `#182533` bubble with `rounded-tl-[4px]`, `#243447` inline keyboard) with no duplicated safety notices.
