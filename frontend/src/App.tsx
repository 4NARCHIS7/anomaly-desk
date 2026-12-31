import { useCallback, useEffect, useState } from "react";
import { ApiError, fetchOverview } from "./api/client";
import { Layout, type ScreenTab } from "./components/Layout";
import { SandboxProvider, useSandbox } from "./lib/sandbox";
import { useSandboxSse, type SseEventEnvelope } from "./lib/useSse";
import { EvalRuntimeScreen } from "./screens/EvalRuntimeScreen";
import { IncidentsScreen } from "./screens/IncidentsScreen";
import { SandboxScreen } from "./screens/SandboxScreen";

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  return (
    tag === "INPUT" ||
    tag === "TEXTAREA" ||
    tag === "SELECT" ||
    target.isContentEditable
  );
}

function AppShell() {
  const { session, clearSandbox } = useSandbox();
  const [activeTab, setActiveTab] = useState<ScreenTab>("incidents");
  const [selectedAnomalyId, setSelectedAnomalyId] = useState<string | null>(null);
  const [activeAnomaliesCount, setActiveAnomaliesCount] = useState<number | null>(null);
  const [refreshTick, setRefreshTick] = useState(0);

  // Keep header incident badge synced immediately when mutating on Sandbox/Runtime tabs
  useEffect(() => {
    if (activeTab === "incidents") return;
    const ctrl = new AbortController();
    fetchOverview({
      days: 30,
      sandboxToken: session?.token,
      signal: ctrl.signal,
    })
      .then((ov) => setActiveAnomaliesCount(ov.active_anomalies_count))
      .catch((err) => {
        if ((err as Error).name === "AbortError") return;
        if (err instanceof ApiError && err.isSandboxExpired) {
          void clearSandbox({ remote: false });
        }
      });
    return () => ctrl.abort();
  }, [activeTab, session?.token, refreshTick, clearSandbox]);

  const handleSelectTab = useCallback((next: ScreenTab) => {
    setActiveTab(next);
    window.scrollTo(0, 0);
  }, []);

  useEffect(() => {
    const onKeyDown = (ev: KeyboardEvent) => {
      if (selectedAnomalyId !== null) return;
      if (ev.ctrlKey || ev.metaKey || ev.altKey || isEditableTarget(ev.target)) return;
      if (ev.key === "1") handleSelectTab("incidents");
      else if (ev.key === "2") handleSelectTab("sandbox");
      else if (ev.key === "3") handleSelectTab("runtime");
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [handleSelectTab, selectedAnomalyId]);

  const handleSseEvent = useCallback((eventType: string, _payload: SseEventEnvelope) => {
    if (
      eventType === "hitl.updated" ||
      eventType === "webhook.delivery" ||
      eventType === "outbox.dlq" ||
      eventType === "telegram.linked"
    ) {
      setRefreshTick((n) => n + 1);
    }
  }, []);

  const sseState = useSandboxSse(session?.token ?? null, handleSseEvent);

  const handleOpenAnomalyFromSandbox = useCallback((anomalyId: string) => {
    setSelectedAnomalyId(anomalyId);
    setActiveTab("incidents");
    window.scrollTo(0, 0);
    setRefreshTick((n) => n + 1);
  }, []);

  return (
    <Layout
      activeTab={activeTab}
      onSelectTab={handleSelectTab}
      sseState={sseState}
      activeAnomaliesCount={activeAnomaliesCount}
    >
      {activeTab === "incidents" && (
        <IncidentsScreen
          refreshTick={refreshTick}
          selectedAnomalyId={selectedAnomalyId}
          onSelectAnomaly={setSelectedAnomalyId}
          onActiveCountChange={setActiveAnomaliesCount}
        />
      )}
      {activeTab === "sandbox" && (
        <SandboxScreen
          onOpenAnomaly={handleOpenAnomalyFromSandbox}
          onSandboxMutated={() => setRefreshTick((n) => n + 1)}
        />
      )}
      {activeTab === "runtime" && <EvalRuntimeScreen refreshTick={refreshTick} />}
    </Layout>
  );
}

export function App() {
  return (
    <SandboxProvider>
      <AppShell />
    </SandboxProvider>
  );
}
