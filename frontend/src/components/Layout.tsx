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
  mobileLabel: string;
  Icon: typeof IconAlertTriangle;
}[] = [
  {
    id: "incidents",
    label: "Инциденты и расследование",
    mobileLabel: "Инциденты",
    Icon: IconAlertTriangle,
  },
  {
    id: "sandbox",
    label: "Песочница и CSV",
    mobileLabel: "Песочница",
    Icon: IconFlask,
  },
  {
    id: "runtime",
    label: "Eval & Runtime",
    mobileLabel: "Eval & Runtime",
    Icon: IconActivity,
  },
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
    <div className="min-h-screen bg-[#F7F8FA] text-[#0F172A]">
      {/* Sticky Top Control Bar */}
      <header className="sticky top-0 z-30 border-b border-[#E2E6EC] bg-white/95 backdrop-blur">
        <div className="mx-auto flex h-14 max-w-[1440px] items-center justify-between gap-3 px-3 sm:px-6">
          {/* Brand */}
          <div className="flex items-center gap-2.5 min-w-0">
            <img
              src="/favicon.svg"
              alt=""
              width={28}
              height={28}
              className="h-7 w-7 shrink-0 rounded-lg"
            />
            <div className="min-w-0">
              <div className="flex items-center gap-1.5">
                <span className="text-[15px] font-bold tracking-tight text-slate-900">
                  AnomalyDesk
                </span>
                <span className="hidden sm:inline rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 font-mono text-[10px] font-medium text-slate-600">
                  0% LLM на числах
                </span>
              </div>
              <p className="hidden md:block text-[11px] text-slate-500 leading-tight">
                WB · Ozon · B2B-Опт 1С — контроль прибыли и безопасный HITL
              </p>
            </div>
          </div>

          {/* Desktop 3-Screen Tabs */}
          <nav
            aria-label="Основные экраны"
            className="hidden md:flex items-center gap-1 rounded-lg border border-[#E2E6EC] bg-[#F1F3F7] p-1"
          >
            {NAV_TABS.map(({ id, label, Icon }) => {
              const active = activeTab === id;
              return (
                <button
                  key={id}
                  type="button"
                  onClick={() => onSelectTab(id)}
                  aria-current={active ? "page" : undefined}
                  className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-[13px] font-medium transition-colors ${
                    active
                      ? "bg-white text-slate-900 shadow-[0_1px_2px_rgba(15,23,42,0.08)]"
                      : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  <Icon size={15} className={active ? "text-indigo-600" : "text-slate-400"} />
                  <span>{label}</span>
                  {id === "incidents" && activeAnomaliesCount !== null && activeAnomaliesCount > 0 && (
                    <span className="rounded-full bg-rose-100 px-1.5 py-0.2 font-mono text-[10px] font-semibold text-rose-700 tabular-nums">
                      {activeAnomaliesCount}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>

          {/* Right Status Cluster (Lazy Sandbox TTL + SSE Live) */}
          <div className="flex items-center gap-2 shrink-0">
            {session ? (
              <div className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-200 bg-indigo-50 px-2 py-1 text-[11px] font-medium text-indigo-900 tabular-nums">
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    sseState === "live"
                      ? "bg-emerald-500"
                      : sseState === "connecting" || sseState === "reconnecting"
                        ? "bg-amber-500 animate-pulse"
                        : "bg-indigo-500"
                  }`}
                  title={`SSE: ${sseState}`}
                />
                <span className="hidden sm:inline">Песочница</span>
                <span className="font-mono font-semibold">{formatCountdown(remainingSeconds)}</span>
                <button
                  type="button"
                  onClick={() => void clearSandbox()}
                  title="Удалить текущую песочницу и вернуться к базовым 90 дням"
                  aria-label="Сбросить песочницу"
                  className="ml-0.5 rounded p-0.5 text-indigo-700 hover:bg-indigo-100"
                >
                  <IconX size={12} />
                </button>
              </div>
            ) : (
              <span
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] font-medium text-slate-600"
                title="Режим просмотра: 0 записей в БД. Песочница создаётся лениво при первом изменении."
              >
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                <span className="hidden sm:inline">База 90 дн. · Read-Only</span>
                <span className="sm:hidden">90 дн.</span>
              </span>
            )}
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="mx-auto max-w-[1440px] px-3 py-4 sm:px-6 sm:py-5 pb-safe-nav md:pb-8">
        {children}
      </main>

      {/* Mobile 360px Sticky Bottom Navigation (strictly 3 tabs) */}
      <nav
        aria-label="Мобильная навигация"
        className="fixed inset-x-0 bottom-0 z-30 border-t border-[#E2E6EC] bg-white/95 backdrop-blur md:hidden"
        style={{ paddingBottom: "env(safe-area-inset-bottom, 0px)" }}
      >
        <div className="grid grid-cols-3">
          {NAV_TABS.map(({ id, mobileLabel, Icon }) => {
            const active = activeTab === id;
            return (
              <button
                key={id}
                type="button"
                onClick={() => onSelectTab(id)}
                aria-current={active ? "page" : undefined}
                className={`flex flex-col items-center justify-center gap-0.5 py-2.5 text-[11px] font-medium transition-colors ${
                  active ? "text-indigo-700" : "text-slate-500"
                }`}
              >
                <div className="relative">
                  <Icon size={18} />
                  {id === "incidents" && activeAnomaliesCount !== null && activeAnomaliesCount > 0 && (
                    <span className="absolute -right-2.5 -top-1.5 rounded-full bg-rose-600 px-1 text-[9px] font-bold text-white tabular-nums">
                      {activeAnomaliesCount}
                    </span>
                  )}
                </div>
                <span className="truncate max-w-[110px]">{mobileLabel}</span>
              </button>
            );
          })}
        </div>
      </nav>
    </div>
  );
}
