import { useCallback, useState } from "react";
import { Layout, type ScreenTab } from "./components/Layout";
import { Card } from "./components/ui/Primitives";
import { SandboxProvider, useSandbox } from "./lib/sandbox";
import { useSandboxSse, type SseEventEnvelope } from "./lib/useSse";
import { IncidentsScreen } from "./screens/IncidentsScreen";

function AppShell() {
  const { session } = useSandbox();
  const [activeTab, setActiveTab] = useState<ScreenTab>("incidents");
  const [selectedAnomalyId, setSelectedAnomalyId] = useState<string | null>(null);
  const [activeAnomaliesCount, setActiveAnomaliesCount] = useState<number | null>(null);
  const [refreshTick, setRefreshTick] = useState(0);

  const handleSseEvent = useCallback((eventType: string, payload: SseEventEnvelope) => {
    if (eventType === "hitl.updated" || eventType === "webhook.delivery" || eventType === "outbox.dlq") {
      setRefreshTick((n) => n + 1);
    }
    if (eventType === "hitl.updated" && typeof payload.anomaly_id === "string") {
      // Keep drawer synced if cloned or updated via Telegram
      setSelectedAnomalyId((cur) => (cur ? cur : null));
    }
  }, []);

  const sseState = useSandboxSse(session?.token ?? null, handleSseEvent);

  return (
    <Layout
      activeTab={activeTab}
      onSelectTab={setActiveTab}
      sseState={sseState}
      activeAnomaliesCount={activeAnomaliesCount}
    >
      {activeTab === "incidents" ? (
        <IncidentsScreen
          refreshTick={refreshTick}
          selectedAnomalyId={selectedAnomalyId}
          onSelectAnomaly={setSelectedAnomalyId}
          onActiveCountChange={setActiveAnomaliesCount}
        />
      ) : (
        <Card className="p-6 text-sm text-slate-600">
          Экран «{activeTab === "sandbox" ? "Песочница и CSV" : "Eval & Runtime"}» будет подключён на следующем шаге.
        </Card>
      )}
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
