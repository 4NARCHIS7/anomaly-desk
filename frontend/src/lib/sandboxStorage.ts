export interface SandboxSession {
  sandboxId: string;
  token: string;
  expiresAt: string;
  ttlMinutes: number;
  maxCsvBytes: number;
  maxCsvRows: number;
}

/**
 * Strictly validates a persisted localStorage sandbox record so partial/corrupt JSON
 * can never crash React screens expecting sandboxId, quotas, or valid timestamps.
 */
export function parseStoredSandboxSession(
  raw: string | null,
  nowMs: number = Date.now(),
): SandboxSession | null {
  if (!raw) return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    return null;
  }

  const obj = parsed as Record<string, unknown>;
  const sandboxId = obj.sandboxId;
  const token = obj.token;
  const expiresAt = obj.expiresAt;
  const ttlMinutes = obj.ttlMinutes;
  const maxCsvBytes = obj.maxCsvBytes;
  const maxCsvRows = obj.maxCsvRows;

  if (
    typeof sandboxId !== "string" ||
    !sandboxId.trim() ||
    typeof token !== "string" ||
    !token.trim() ||
    typeof expiresAt !== "string" ||
    !expiresAt.trim()
  ) {
    return null;
  }

  const expMs = Date.parse(expiresAt);
  if (Number.isNaN(expMs) || expMs <= nowMs + 5_000) {
    return null;
  }

  if (
    typeof ttlMinutes !== "number" ||
    !Number.isFinite(ttlMinutes) ||
    ttlMinutes <= 0 ||
    typeof maxCsvBytes !== "number" ||
    !Number.isFinite(maxCsvBytes) ||
    maxCsvBytes <= 0 ||
    typeof maxCsvRows !== "number" ||
    !Number.isFinite(maxCsvRows) ||
    maxCsvRows <= 0
  ) {
    return null;
  }

  return {
    sandboxId: sandboxId.trim(),
    token: token.trim(),
    expiresAt: expiresAt.trim(),
    ttlMinutes,
    maxCsvBytes,
    maxCsvRows,
  };
}
