import { useCallback, useState } from "react";
import { Layout, type ScreenTab } from "./components/Layout";
import { SandboxProvider, useSandbox } from "./lib/sandbox";
import { useSandboxSse, type SseEventEnvelope } from "./lib/useSse";
import { EvalRuntimeScreen } from "./screens/EvalRuntimeScreen";
import { IncidentsScreen } from "./screens/IncidentsScreen";
import { SandboxScreen } from "./screens/SandboxScreen";

function AppShell() {
  const { session } = useSandbox();
  const [activeTab, setActiveTab] = useState<ScreenTab>("incidents");
  const [selectedAnomalyId, setSelectedAnomalyId] = useState<string | null>(null);
  const [activeAnomaliesCount, setActiveAnomaliesCount] = useState<number | null>(null);
  const [refreshTick, setRefreshTick] = useState(0);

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
    setRefreshTick((n) => n + 1);
  }, []);

  return (
    <Layout
      activeTab={activeTab}
      onSelectTab={setActiveTab}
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
