import type {
  AnomalyDetailResponse,
  AnomalyListResponse,
  ChannelCode,
  CreateSandboxResponse,
  DlqReplayResponse,
  EvalReportResponse,
  ExplainAnomalyRequest,
  ExplainAnomalyResponse,
  ExportFormat,
  HitlActionRequest,
  HitlActionResponse,
  IngestBatchResponse,
  OverviewResponse,
  RuntimeStatusResponse,
  SampleCsvPreset,
  SandboxBatchesResponse,
  SimulateSandboxRequest,
  SimulateSandboxResponse,
  TelegramLinkResponse,
  TelegramPreviewResponse,
  TelegramStatusResponse,
  TestVerifierRequest,
  TestVerifierResponse,
  WebhookInspectorMode,
  WebhookInspectorResponse,
  WebhookTestPingResponse,
} from "./types";

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }

  get isConflict(): boolean {
    return this.status === 409;
  }

  get isSandboxExpired(): boolean {
    return this.status === 401 || this.status === 410;
  }

  get isRateLimited(): boolean {
    return this.status === 429;
  }
}

interface RequestOptions {
  method?: "GET" | "POST" | "DELETE";
  sandboxToken?: string | null;
  idempotencyKey?: string;
  body?: unknown;
  signal?: AbortSignal;
}

function localizeHttpError(status: number, rawDetail: string): string {
  if (status === 413) {
    if (/[А-Яа-яЁё]/.test(rawDetail)) return rawDetail;
    return (
      "Файл слишком большой (413): превышен лимит размера CSV — 2 МБ. " +
      "Сократите период выгрузки или оставьте только нужные колонки."
    );
  }
  if (status === 429) {
    if (rawDetail.includes("client IP")) {
      return (
        "Лимит песочниц (429): с этого IP уже открыт максимум активных песочниц (до 3 на IP). " +
        "Закройте лишнюю сессию кнопкой «×» или подождите истечения TTL (автоочистка GC)."
      );
    }
    if (rawDetail.includes("Global active sandbox")) {
      return (
        "Достигнут общий лимит активных песочниц на демо-сервере (429). " +
        "Попробуйте снова через пару минут после автоочистки истёкших сессий."
      );
    }
    return `Превышен лимит запросов (429): ${rawDetail}`;
  }
  return rawDetail;
}

function extractErrorDetail(payload: unknown, fallback: string): string {
  if (typeof payload === "object" && payload !== null && "detail" in payload) {
    const detail = (payload as { detail: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) {
      return detail;
    }
    if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0];
      if (typeof first === "object" && first !== null && "msg" in first) {
        return String((first as { msg: unknown }).msg);
      }
    }
  }
  return fallback;
}

async function requestJson<T>(url: string, opts: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = {
    Accept: "application/json",
  };
  if (opts.sandboxToken) {
    headers["X-Sandbox-Token"] = opts.sandboxToken;
  }
  if (opts.idempotencyKey) {
    headers["Idempotency-Key"] = opts.idempotencyKey;
  }
  let body: BodyInit | undefined;
  if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.body);
  }

  const res = await fetch(url, {
    method: opts.method ?? "GET",
    headers,
    body,
    signal: opts.signal,
  });

  if (!res.ok) {
    let payload: unknown = null;
    try {
      payload = await res.json();
    } catch {
      // Non-JSON error body
    }
    throw new ApiError(
      res.status,
      localizeHttpError(res.status, extractErrorDetail(payload, `HTTP ${res.status}`)),
    );
  }

  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

function buildQuery(params: Record<string, string | number | boolean | null | undefined>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== null && v !== undefined && v !== "") {
      sp.set(k, String(v));
    }
  }
  const qs = sp.toString();
  return qs ? `?${qs}` : "";
}

// --- Overview & Anomalies ---

export function fetchOverview(params: {
  days: number;
  channel?: ChannelCode | null;
  sandboxToken?: string | null;
  signal?: AbortSignal;
}): Promise<OverviewResponse> {
  const qs = buildQuery({ days: params.days, channel: params.channel ?? undefined });
  return requestJson<OverviewResponse>(`/api/v1/overview${qs}`, {
    sandboxToken: params.sandboxToken,
    signal: params.signal,
  });
}

export function fetchAnomalies(params: {
  channel?: ChannelCode | null;
  includeAbstentions?: boolean;
  sandboxToken?: string | null;
  signal?: AbortSignal;
}): Promise<AnomalyListResponse> {
  const qs = buildQuery({
    channel: params.channel ?? undefined,
    include_abstentions: params.includeAbstentions ?? true,
  });
  return requestJson<AnomalyListResponse>(`/api/v1/anomalies${qs}`, {
    sandboxToken: params.sandboxToken,
    signal: params.signal,
  });
}

export function fetchAnomalyDetail(
  anomalyId: string,
  sandboxToken?: string | null,
  signal?: AbortSignal,
): Promise<AnomalyDetailResponse> {
  return requestJson<AnomalyDetailResponse>(`/api/v1/anomalies/${encodeURIComponent(anomalyId)}`, {
    sandboxToken,
    signal,
  });
}

export function explainAnomaly(
  anomalyId: string,
  payload: ExplainAnomalyRequest,
  sandboxToken?: string | null,
): Promise<ExplainAnomalyResponse> {
  return requestJson<ExplainAnomalyResponse>(
    `/api/v1/anomalies/${encodeURIComponent(anomalyId)}/explain`,
    {
      method: "POST",
      sandboxToken,
      body: payload,
    },
  );
}

export function executeHitlAction(
  anomalyId: string,
  payload: HitlActionRequest,
  sandboxToken: string,
  idempotencyKey: string,
): Promise<HitlActionResponse> {
  return requestJson<HitlActionResponse>(
    `/api/v1/anomalies/${encodeURIComponent(anomalyId)}/actions`,
    {
      method: "POST",
      sandboxToken,
      idempotencyKey,
      body: payload,
    },
  );
}

/** Downloads CSV/XLSX/MD via fetch so X-Sandbox-Token header is preserved without leaking in URL. */
export async function downloadExportFile(params: {
  anomalyId?: string;
  format: ExportFormat;
  channel?: ChannelCode | null;
  sandboxToken?: string | null;
}): Promise<string> {
  const baseUrl = params.anomalyId
    ? `/api/v1/anomalies/${encodeURIComponent(params.anomalyId)}/export`
    : "/api/v1/anomalies/export";
  const qs = buildQuery({
    format: params.format,
    channel: params.anomalyId ? undefined : (params.channel ?? undefined),
  });
  const headers: Record<string, string> = {};
  if (params.sandboxToken) {
    headers["X-Sandbox-Token"] = params.sandboxToken;
  }

  const res = await fetch(`${baseUrl}${qs}`, { headers });
  if (!res.ok) {
    let payload: unknown = null;
    try {
      payload = await res.json();
    } catch {
      // ignore
    }
    throw new ApiError(res.status, extractErrorDetail(payload, `Ошибка экспорта (${res.status})`));
  }

  const blob = await res.blob();
  const cd = res.headers.get("content-disposition") ?? "";
  const match = /filename="([^"]+)"/.exec(cd);
  const filename = match?.[1] ?? `anomalydesk_export.${params.format}`;

  const objectUrl = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = objectUrl;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1500);
  return filename;
}

// --- Telegram HITL ---

export function fetchTelegramStatus(
  sandboxToken?: string | null,
  signal?: AbortSignal,
): Promise<TelegramStatusResponse> {
  return requestJson<TelegramStatusResponse>("/api/v1/telegram/status", {
    sandboxToken,
    signal,
  });
}

export function fetchTelegramPreview(
  anomalyId: string,
  sandboxToken?: string | null,
  signal?: AbortSignal,
): Promise<TelegramPreviewResponse> {
  return requestJson<TelegramPreviewResponse>(
    `/api/v1/telegram/preview/${encodeURIComponent(anomalyId)}`,
    {
      sandboxToken,
      signal,
    },
  );
}

export function createTelegramLink(sandboxToken: string): Promise<TelegramLinkResponse> {
  return requestJson<TelegramLinkResponse>("/api/v1/telegram/link", {
    method: "POST",
    sandboxToken,
  });
}

// --- CoW Sandbox & CSV Ingest ---

export function createSandbox(): Promise<CreateSandboxResponse> {
  return requestJson<CreateSandboxResponse>("/api/v1/sandboxes", { method: "POST" });
}

export function deleteCurrentSandbox(sandboxToken: string): Promise<void> {
  return requestJson<void>("/api/v1/sandboxes/current", {
    method: "DELETE",
    sandboxToken,
  });
}

export function fetchSandboxBatches(
  sandboxToken: string,
  signal?: AbortSignal,
): Promise<SandboxBatchesResponse> {
  return requestJson<SandboxBatchesResponse>("/api/v1/sandboxes/batches", {
    sandboxToken,
    signal,
  });
}

export function simulateSandboxAnomaly(
  preset: SimulateSandboxRequest["preset"],
  sandboxToken: string,
): Promise<SimulateSandboxResponse> {
  return requestJson<SimulateSandboxResponse>("/api/v1/sandboxes/simulate", {
    method: "POST",
    sandboxToken,
    body: { preset },
  });
}

export async function fetchSampleCsvBytes(
  preset: SampleCsvPreset,
): Promise<{ bytes: ArrayBuffer; filename: string; channelCode: ChannelCode }> {
  const res = await fetch(`/api/v1/sandboxes/sample-csv/${encodeURIComponent(preset)}`);
  if (!res.ok) {
    throw new ApiError(res.status, `Не удалось загрузить пример CSV (${res.status})`);
  }
  const cd = res.headers.get("content-disposition") ?? "";
  const match = /filename="([^"]+)"/.exec(cd);
  const filename = match?.[1] ?? `${preset}.csv`;
  const ch = (res.headers.get("x-sample-channel") ?? "wb") as ChannelCode;
  const bytes = await res.arrayBuffer();
  return { bytes, filename, channelCode: ch };
}

export async function uploadSandboxCsvRaw(params: {
  rawBody: Blob | ArrayBuffer;
  channelCode: ChannelCode;
  filename: string;
  sandboxToken: string;
}): Promise<IngestBatchResponse> {
  const qs = buildQuery({
    channel_code: params.channelCode,
    filename: params.filename,
  });
  const res = await fetch(`/api/v1/sandboxes/csv${qs}`, {
    method: "POST",
    headers: {
      "Content-Type": "text/csv",
      "X-Sandbox-Token": params.sandboxToken,
      Accept: "application/json",
    },
    body: params.rawBody,
  });
  if (!res.ok) {
    let payload: unknown = null;
    try {
      payload = await res.json();
    } catch {
      // ignore
    }
    throw new ApiError(
      res.status,
      localizeHttpError(res.status, extractErrorDetail(payload, `Ошибка загрузки CSV (${res.status})`)),
    );
  }
  return (await res.json()) as IngestBatchResponse;
}

export function confirmSandboxBatch(
  batchId: string,
  sandboxToken: string,
): Promise<IngestBatchResponse> {
  return requestJson<IngestBatchResponse>(
    `/api/v1/sandboxes/batches/${encodeURIComponent(batchId)}/confirm`,
    {
      method: "POST",
      sandboxToken,
      body: { actor: "sandbox_user" },
    },
  );
}

export function rejectSandboxBatch(
  batchId: string,
  sandboxToken: string,
): Promise<IngestBatchResponse> {
  return requestJson<IngestBatchResponse>(
    `/api/v1/sandboxes/batches/${encodeURIComponent(batchId)}/reject`,
    {
      method: "POST",
      sandboxToken,
      body: { actor: "sandbox_user" },
    },
  );
}

// --- Eval, Verifier, Runtime & Webhook Inspector ---

export function fetchEvalReport(signal?: AbortSignal): Promise<EvalReportResponse> {
  return requestJson<EvalReportResponse>("/api/v1/eval/report", { signal });
}

export function runTestVerifier(
  payload: TestVerifierRequest,
  sandboxToken?: string | null,
): Promise<TestVerifierResponse> {
  return requestJson<TestVerifierResponse>("/api/v1/eval/test-verifier", {
    method: "POST",
    sandboxToken,
    body: payload,
  });
}

export function fetchRuntimeStatus(
  sandboxToken?: string | null,
  signal?: AbortSignal,
): Promise<RuntimeStatusResponse> {
  return requestJson<RuntimeStatusResponse>("/api/v1/runtime/status", {
    sandboxToken,
    signal,
  });
}

export function fetchWebhookInspector(
  sandboxToken: string,
  signal?: AbortSignal,
): Promise<WebhookInspectorResponse> {
  return requestJson<WebhookInspectorResponse>("/api/v1/webhooks/inspector", {
    sandboxToken,
    signal,
  });
}

export function setWebhookInspectorMode(
  mode: WebhookInspectorMode,
  sandboxToken: string,
): Promise<WebhookInspectorResponse> {
  return requestJson<WebhookInspectorResponse>("/api/v1/webhooks/inspector/mode", {
    method: "POST",
    sandboxToken,
    body: { mode },
  });
}

export function sendWebhookTestPing(
  sandboxToken: string,
  eventType = "webhook.test_ping",
): Promise<WebhookTestPingResponse> {
  return requestJson<WebhookTestPingResponse>("/api/v1/webhooks/test-ping", {
    method: "POST",
    sandboxToken,
    body: { event_type: eventType },
  });
}

export function replayWebhookDlqJob(
  jobId: string,
  sandboxToken: string,
): Promise<DlqReplayResponse> {
  return requestJson<DlqReplayResponse>(
    `/api/v1/webhooks/dlq/${encodeURIComponent(jobId)}/replay`,
    {
      method: "POST",
      sandboxToken,
    },
  );
}
