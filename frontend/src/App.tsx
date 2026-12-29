import { useCallback, useState } from "react";
import { Layout, type ScreenTab } from "./components/Layout";
import { Card } from "./components/ui/Primitives";
import { SandboxProvider, useSandbox } from "./lib/sandbox";
import { useSandboxSse, type SseEventEnvelope } from "./lib/useSse";

function AppShell() {
  const { session } = useSandbox();
  const [activeTab, setActiveTab] = useState<ScreenTab>("incidents");
  const [lastSseTick, setLastSseTick] = useState(0);

  const handleSseEvent = useCallback((_eventType: string, _payload: SseEventEnvelope) => {
    setLastSseTick((n) => n + 1);
  }, []);

  const sseState = useSandboxSse(session?.token ?? null, handleSseEvent);

  return (
    <Layout
      activeTab={activeTab}
      onSelectTab={setActiveTab}
      sseState={sseState}
      activeAnomaliesCount={null}
    >
      <Card className="p-6 text-sm text-slate-600">
        AnomalyDesk SPA scaffold ready — active tab: <strong>{activeTab}</strong> (SSE events:{" "}
        {lastSseTick}).
      </Card>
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
