import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";
import {
  ApiError,
  deleteCurrentSandbox,
  executeHitlAction,
  fetchOverview,
  uploadSandboxCsvRaw,
} from "../src/api/client.ts";

const ORIGINAL_FETCH = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = ORIGINAL_FETCH;
});

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("api/client.ts — HTTP contract, headers & RU error localization", () => {
  it("exposes semantic ApiError helpers for 409, 401/410, and 429", () => {
    assert.equal(new ApiError(409, "conflict").isConflict, true);
    assert.equal(new ApiError(401, "expired").isSandboxExpired, true);
    assert.equal(new ApiError(410, "gone").isSandboxExpired, true);
    assert.equal(new ApiError(429, "limit").isRateLimited, true);
    assert.equal(new ApiError(500, "err").isConflict, false);
  });

  it("serializes query params and attaches X-Sandbox-Token on fetchOverview", async () => {
    let capturedUrl = "";
    let capturedHeaders: Record<string, string> = {};
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      capturedUrl = String(input);
      capturedHeaders = (init?.headers ?? {}) as Record<string, string>;
      return jsonResponse({ period_start: "2026-11-28" });
    }) as typeof fetch;

    await fetchOverview({ days: 30, channel: "wb", sandboxToken: "sbx_tok_123" });
    assert.equal(capturedUrl, "/api/v1/overview?days=30&channel=wb");
    assert.equal(capturedHeaders["X-Sandbox-Token"], "sbx_tok_123");
    assert.equal(capturedHeaders.Accept, "application/json");
  });

  it("attaches both X-Sandbox-Token and Idempotency-Key on executeHitlAction", async () => {
    let capturedMethod = "";
    let capturedUrl = "";
    let capturedHeaders: Record<string, string> = {};
    let capturedBody = "";
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      capturedUrl = String(input);
      capturedMethod = init?.method ?? "";
      capturedHeaders = (init?.headers ?? {}) as Record<string, string>;
      capturedBody = String(init?.body ?? "");
      return jsonResponse({ anomaly: { id: "a1", version: 2 }, outbox_job_ids: [] });
    }) as typeof fetch;

    await executeHitlAction(
      "anom/1",
      {
        target_status: "approved",
        expected_version: 1,
        idempotency_key: "idem_abc",
        actor: "sandbox_user",
        actor_channel: "telegram_preview",
        reason: null,
        proposed_action: null,
      },
      "sbx_tok_456",
      "idem_abc",
    );

    assert.equal(capturedMethod, "POST");
    assert.equal(capturedUrl, "/api/v1/anomalies/anom%2F1/actions");
    assert.equal(capturedHeaders["X-Sandbox-Token"], "sbx_tok_456");
    assert.equal(capturedHeaders["Idempotency-Key"], "idem_abc");
    assert.match(capturedBody, /"expected_version":1/);
  });

  it("handles 204 No Content cleanly on deleteCurrentSandbox", async () => {
    globalThis.fetch = (async () => new Response(null, { status: 204 })) as typeof fetch;
    const res = await deleteCurrentSandbox("sbx_tok_789");
    assert.equal(res, undefined);
  });

  it("localizes English 413 and 429 IP/global errors into Russian", async () => {
    globalThis.fetch = (async () =>
      jsonResponse({ detail: "Request Entity Too Large" }, 413)) as typeof fetch;
    await assert.rejects(
      () =>
        uploadSandboxCsvRaw({
          rawBody: new Uint8Array([1, 2, 3]).buffer,
          channelCode: "wb",
          filename: "big.csv",
          sandboxToken: "sbx_1",
        }),
      (err: unknown) =>
        err instanceof ApiError &&
        err.status === 413 &&
        err.detail.includes("2 МБ") &&
        /[А-Яа-яЁё]/.test(err.detail),
    );

    globalThis.fetch = (async () =>
      jsonResponse({ detail: "Active sandbox quota reached for client IP" }, 429)) as typeof fetch;
    await assert.rejects(
      () => fetchOverview({ days: 30 }),
      (err: unknown) =>
        err instanceof ApiError && err.isRateLimited && err.detail.includes("до 3 на IP"),
    );

    globalThis.fetch = (async () =>
      jsonResponse({ detail: "Global active sandbox capacity reached" }, 429)) as typeof fetch;
    await assert.rejects(
      () => fetchOverview({ days: 30 }),
      (err: unknown) =>
        err instanceof ApiError && err.isRateLimited && err.detail.includes("общий лимит"),
    );
  });

  it("extracts FastAPI Pydantic validation list detail messages", async () => {
    globalThis.fetch = (async () =>
      jsonResponse({ detail: [{ loc: ["body", "days"], msg: "Input should be >= 7" }] }, 422)) as typeof fetch;

    await assert.rejects(
      () => fetchOverview({ days: 1 }),
      (err: unknown) => err instanceof ApiError && err.status === 422 && err.detail === "Input should be >= 7",
    );
  });
});
