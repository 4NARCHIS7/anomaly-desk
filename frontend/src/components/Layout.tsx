import type { ReactNode } from "react";
import { formatCountdown } from "../lib/format";
import { useSandbox } from "../lib/sandbox";
import type { SseConnectionState } from "../lib/useSse";
import {
  IconActivity,
  IconAlertTriangle,
  IconFlask,
  IconX,
} from "./ui/Icons";

export type ScreenTab = "incidents" | "sandbox" | "runtime";

const NAV_TABS: readonly {
  id: ScreenTab;
  label: string;
  shortcut: string;
  Icon: typeof IconAlertTriangle;
}[] = [
  { id: "incidents", label: "Инциденты", shortcut: "1", Icon: IconAlertTriangle },
  { id: "sandbox", label: "Песочница", shortcut: "2", Icon: IconFlask },
  { id: "runtime", label: "Eval & Runtime", shortcut: "3", Icon: IconActivity },
];

export function Layout({
  activeTab,
  onSelectTab,
  sseState,
  activeAnomaliesCount,
  children,
}: {
  activeTab: ScreenTab;
  onSelectTab: (tab: ScreenTab) => void;
  sseState: SseConnectionState;
  activeAnomaliesCount: number | null;
  children: ReactNode;
}) {
  const { session, remainingSeconds, clearSandbox } = useSandbox();

  return (
    <div className="min-h-screen bg-[#F4F3EF] text-[#141413]">
      {/* Flat Swiss Ledger Top Bar (min-h-12, zero shadows, zero overflow at 1024px) */}
      <header className="sticky top-0 z-30 border-b border-[#E2E0D8] bg-white">
        <div className="mx-auto flex min-h-12 max-w-[1440px] items-center justify-between gap-3 px-3 sm:px-6">
          {/* Brand + Quiet Architecture Line */}
          <div className="flex items-center gap-2.5 min-w-0">
            <img
              src="/favicon.svg"
              alt=""
              width={24}
              height={24}
              className="h-6 w-6 shrink-0"
            />
            <div className="flex items-baseline gap-2.5 min-w-0">
              <span className="text-[14px] font-bold tracking-tight text-[#141413] whitespace-nowrap">
                AnomalyDesk
              </span>
              <span className="hidden xl:inline ml-mono-token truncate">
                PG 16 · SKIP LOCKED · CoW · 4-gate
              </span>
            </div>
          </div>

          {/* Desktop 3-Screen Tabs (single clean row at 1024px and 1440px) */}
          <nav
            aria-label="Основные экраны"
            className="hidden md:flex items-center gap-5 self-stretch shrink-0"
          >
            {NAV_TABS.map(({ id, label, shortcut, Icon }) => {
              const active = activeTab === id;
              return (
                <button
                  key={id}
                  type="button"
                  onClick={() => onSelectTab(id)}
                  aria-current={active ? "page" : undefined}
                  title={`${label} (${shortcut})`}
                  className={`relative inline-flex items-center gap-1.5 self-stretch border-b-2 px-1 text-[13px] whitespace-nowrap shrink-0 transition-colors cursor-pointer ${
                    active
                      ? "border-[#0D4F55] font-semibold text-[#141413]"
                      : "border-transparent font-medium text-[#52504A] hover:text-[#141413]"
                  }`}
                >
                  <Icon size={14} className={active ? "text-[#0D4F55]" : "text-[#78756D]"} />
                  <span>{label}</span>
                  {id === "incidents" && activeAnomaliesCount !== null && activeAnomaliesCount > 0 && (
                    <span className="ml-badge ml-badge-loss !px-1.5 !py-0 font-mono text-[10px] tabular-nums">
                      {activeAnomaliesCount}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>

          {/* Right Status Cluster (Contour / Sandbox TTL + SSE dot) */}
          <div className="flex items-center gap-2 shrink-0">
            {session ? (
              <div className="inline-flex items-center gap-1.5 border border-[#BFD3D4] bg-[#E6EFEF] px-2 py-1 text-[11px] font-medium text-[#0D4F55] tabular-nums">
                <span
                  className={`h-1.5 w-1.5 rounded-full shrink-0 ${
                    sseState === "live"
                      ? "bg-[#1F6E43]"
                      : sseState === "connecting" || sseState === "reconnecting"
                        ? "bg-[#9A5B13]"
                        : "bg-[#0D4F55]"
                  }`}
                  title={`SSE: ${sseState}`}
                />
                <span className="hidden sm:inline whitespace-nowrap">CoW</span>
                <span className="font-mono font-semibold whitespace-nowrap">
                  {formatCountdown(remainingSeconds)}
                </span>
                <button
                  type="button"
                  onClick={() => void clearSandbox()}
                  title="Удалить текущую песочницу и вернуться к базовым 90 дням"
                  aria-label="Сбросить песочницу"
                  className="ml-touch -mr-1.5 -my-1.5 md:m-0 md:p-0.5 text-[#0D4F55] hover:bg-[#BFD3D4]/40 cursor-pointer"
                >
                  <IconX size={13} />
                </button>
              </div>
            ) : (
              <span
                className="inline-flex items-center gap-1.5 border border-[#E2E0D8] bg-[#ECEAE3] px-2 py-1 text-[11px] font-medium text-[#52504A] whitespace-nowrap"
                title="Режим просмотра: 0 записей в БД. Песочница создаётся лениво при первом изменении."
              >
                <span className="h-1.5 w-1.5 rounded-full bg-[#1F6E43] shrink-0" />
                <span className="hidden sm:inline">База 90 дн. · Read-Only</span>
                <span className="sm:hidden">90 дн.</span>
              </span>
            )}
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="mx-auto max-w-[1440px] px-3 py-3 sm:px-6 sm:py-4 pb-safe-nav md:pb-8">
        {children}
      </main>

      {/* Mobile 360px Bottom Navigation (strictly 3 tabs, inset focus ring, >=44px targets) */}
      <nav
        aria-label="Мобильная навигация"
        className="fixed inset-x-0 bottom-0 z-30 border-t border-[#E2E0D8] bg-white md:hidden"
        style={{ paddingBottom: "env(safe-area-inset-bottom, 0px)" }}
      >
        <div className="grid grid-cols-3">
          {NAV_TABS.map(({ id, label, Icon }) => {
            const active = activeTab === id;
            return (
              <button
                key={id}
                type="button"
                onClick={() => onSelectTab(id)}
                aria-current={active ? "page" : undefined}
                className={`flex min-h-[54px] flex-col items-center justify-center gap-1 border-t-2 py-1.5 text-[11px] transition-colors ${
                  active
                    ? "border-[#0D4F55] font-semibold text-[#0D4F55]"
                    : "border-transparent font-medium text-[#52504A]"
                }`}
              >
                <span className="relative inline-flex">
                  <Icon size={17} />
                  {id === "incidents" && activeAnomaliesCount !== null && activeAnomaliesCount > 0 && (
                    <span className="absolute -right-2.5 -top-1.5 min-w-[16px] rounded-[2px] bg-[#B42318] px-1 text-center font-mono text-[9px] font-bold leading-[14px] text-white tabular-nums">
                      {activeAnomaliesCount}
                    </span>
                  )}
                </span>
                <span className="truncate max-w-[110px]">{label}</span>
              </button>
            );
          })}
        </div>
      </nav>
    </div>
  );
}
