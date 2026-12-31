import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { createSandbox, deleteCurrentSandbox } from "../api/client";
import type { CreateSandboxResponse } from "../api/types";
import { parseStoredSandboxSession, type SandboxSession } from "./sandboxStorage";

export type { SandboxSession } from "./sandboxStorage";

const STORAGE_KEY = "anomalydesk.sandbox.v1";

interface SandboxContextValue {
  session: SandboxSession | null;
  remainingSeconds: number;
  isCreating: boolean;
  /** Lazily creates a sandbox ONLY when a mutating action actually needs one. */
  ensureSandbox: () => Promise<SandboxSession>;
  /** Releases current sandbox on server (DELETE /sandboxes/current) and clears local state. */
  clearSandbox: (options?: { remote?: boolean }) => Promise<void>;
}

const SandboxContext = createContext<SandboxContextValue | null>(null);

function loadStoredSession(): SandboxSession | null {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const valid = parseStoredSandboxSession(raw);
    if (valid === null) {
      window.localStorage.removeItem(STORAGE_KEY);
    }
    return valid;
  } catch {
    return null;
  }
}

function persistSession(session: SandboxSession | null): void {
  try {
    if (session === null) {
      window.localStorage.removeItem(STORAGE_KEY);
    } else {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(session));
    }
  } catch {
    // Ignore storage quota / private-mode restrictions
  }
}

function toSession(res: CreateSandboxResponse): SandboxSession {
  return {
    sandboxId: res.sandbox_id,
    token: res.sandbox_token,
    expiresAt: res.expires_at,
    ttlMinutes: res.ttl_minutes,
    maxCsvBytes: res.max_csv_bytes,
    maxCsvRows: res.max_csv_rows,
  };
}

export function SandboxProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<SandboxSession | null>(() => loadStoredSession());
  const [isCreating, setIsCreating] = useState(false);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const inflightRef = useRef<Promise<SandboxSession> | null>(null);
  const deletingRef = useRef(false);

  useEffect(() => {
    if (!session) return;
    const timer = window.setInterval(() => {
      const current = Date.now();
      setNowMs(current);
      if (Date.parse(session.expiresAt) <= current) {
        setSession(null);
        persistSession(null);
      }
    }, 1000);
    return () => window.clearInterval(timer);
  }, [session]);

  const clearSandbox = useCallback(
    async (options?: { remote?: boolean }) => {
      const tokenToDelete = session?.token ?? null;
      setSession(null);
      persistSession(null);
      if ((options?.remote ?? true) && tokenToDelete && !deletingRef.current) {
        deletingRef.current = true;
        try {
          await deleteCurrentSandbox(tokenToDelete);
        } catch {
          // Best-effort cleanup if sandbox already expired or network unavailable
        } finally {
          deletingRef.current = false;
        }
      }
    },
    [session?.token],
  );

  const ensureSandbox = useCallback(async (): Promise<SandboxSession> => {
    if (session && Date.parse(session.expiresAt) > Date.now() + 5_000) {
      return session;
    }
    if (inflightRef.current) {
      return inflightRef.current;
    }
    setIsCreating(true);
    const promise = createSandbox()
      .then((res) => {
        const next = toSession(res);
        setSession(next);
        persistSession(next);
        setNowMs(Date.now());
        return next;
      })
      .finally(() => {
        inflightRef.current = null;
        setIsCreating(false);
      });
    inflightRef.current = promise;
    return promise;
  }, [session]);

  const remainingSeconds = useMemo(() => {
    if (!session) return 0;
    const expMs = Date.parse(session.expiresAt);
    if (Number.isNaN(expMs)) return 0;
    return Math.max(0, Math.floor((expMs - nowMs) / 1000));
  }, [session, nowMs]);

  const value = useMemo<SandboxContextValue>(
    () => ({
      session,
      remainingSeconds,
      isCreating,
      ensureSandbox,
      clearSandbox,
    }),
    [session, remainingSeconds, isCreating, ensureSandbox, clearSandbox],
  );

  return <SandboxContext.Provider value={value}>{children}</SandboxContext.Provider>;
}

export function useSandbox(): SandboxContextValue {
  const ctx = useContext(SandboxContext);
  if (!ctx) {
    throw new Error("useSandbox must be used within SandboxProvider");
  }
  return ctx;
}
