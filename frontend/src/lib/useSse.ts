import { useEffect, useRef, useState } from "react";

export type SseConnectionState = "idle" | "connecting" | "live" | "reconnecting";

export interface SseEventEnvelope {
  event: string;
  sandbox_id?: string;
  anomaly_id?: string;
  status?: string;
  version?: number;
  job_id?: string;
  delivery_status?: string;
  [key: string]: unknown;
}

/**
 * Subscribes to /api/v1/events/stream?sandbox_token=... ONLY when an active sandbox token exists.
 * Preserves lazy sandbox creation (0 SSE connections during anonymous read-only browsing).
 */
export function useSandboxSse(
  sandboxToken: string | null,
  onEvent: (eventType: string, payload: SseEventEnvelope) => void,
): SseConnectionState {
  const [state, setState] = useState<SseConnectionState>("idle");
  const handlerRef = useRef(onEvent);
  handlerRef.current = onEvent;

  useEffect(() => {
    if (!sandboxToken) {
      setState("idle");
      return;
    }

    setState("connecting");
    const url = `/api/v1/events/stream?sandbox_token=${encodeURIComponent(sandboxToken)}`;
    const source = new EventSource(url);

    const handleNamed = (eventType: string) => (ev: MessageEvent<string>) => {
      try {
        const parsed: unknown = JSON.parse(ev.data);
        if (typeof parsed === "object" && parsed !== null) {
          handlerRef.current(eventType, parsed as SseEventEnvelope);
        }
      } catch {
        handlerRef.current(eventType, { event: eventType });
      }
    };

    const eventNames = [
      "connected",
      "hitl.updated",
      "webhook.delivery",
      "outbox.dlq",
      "telegram.linked",
    ];
    const listeners = eventNames.map((name) => {
      const fn = handleNamed(name);
      source.addEventListener(name, fn as EventListener);
      return [name, fn] as const;
    });

    source.onopen = () => {
      setState("live");
    };

    source.onerror = () => {
      setState((prev) => (prev === "idle" ? "idle" : "reconnecting"));
    };

    return () => {
      for (const [name, fn] of listeners) {
        source.removeEventListener(name, fn as EventListener);
      }
      source.close();
      setState("idle");
    };
  }, [sandboxToken]);

  return state;
}
