import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { parseStoredSandboxSession } from "../src/lib/sandboxStorage.ts";
import { SSE_EVENT_NAMES } from "../src/lib/sseEvents.ts";

describe("sandboxStorage.ts — strict localStorage schema validation", () => {
  const nowMs = Date.parse("2026-12-30T12:00:00Z");

  it("accepts a complete valid non-expired sandbox session", () => {
    const raw = JSON.stringify({
      sandboxId: "11111111-1111-1111-1111-111111111111",
      token: "sbx_valid_token",
      expiresAt: "2026-12-30T13:00:00Z",
      ttlMinutes: 60,
      maxCsvBytes: 2_097_152,
      maxCsvRows: 10_000,
    });
    const parsed = parseStoredSandboxSession(raw, nowMs);
    assert.ok(parsed);
    assert.equal(parsed.sandboxId, "11111111-1111-1111-1111-111111111111");
    assert.equal(parsed.token, "sbx_valid_token");
  });

  it("rejects partial JSON missing sandboxId or numeric quotas (prevents SandboxScreen crash)", () => {
    assert.equal(
      parseStoredSandboxSession(
        JSON.stringify({ token: "x", expiresAt: "2099-01-01T00:00:00Z" }),
        nowMs,
      ),
      null,
    );
    assert.equal(
      parseStoredSandboxSession(
        JSON.stringify({
          sandboxId: "abc",
          token: "x",
          expiresAt: "2099-01-01T00:00:00Z",
          ttlMinutes: 60,
          maxCsvBytes: "2097152",
          maxCsvRows: 10_000,
        }),
        nowMs,
      ),
      null,
    );
  });

  it("rejects expired, malformed, array, and non-positive quota records", () => {
    assert.equal(parseStoredSandboxSession("not-json", nowMs), null);
    assert.equal(parseStoredSandboxSession("[]", nowMs), null);
    assert.equal(
      parseStoredSandboxSession(
        JSON.stringify({
          sandboxId: "abc",
          token: "x",
          expiresAt: "2026-12-30T12:00:02Z",
          ttlMinutes: 60,
          maxCsvBytes: 1024,
          maxCsvRows: 10,
        }),
        nowMs,
      ),
      null,
    );
    assert.equal(
      parseStoredSandboxSession(
        JSON.stringify({
          sandboxId: "abc",
          token: "x",
          expiresAt: "2099-01-01T00:00:00Z",
          ttlMinutes: 0,
          maxCsvBytes: 1024,
          maxCsvRows: 10,
        }),
        nowMs,
      ),
      null,
    );
  });
});

describe("sseEvents.ts — matches backend SseHub frame names", () => {
  it("listens for sse.connected (not legacy connected) and all HITL/webhook events", () => {
    assert.ok(SSE_EVENT_NAMES.includes("sse.connected"));
    assert.ok(!SSE_EVENT_NAMES.includes("connected" as never));
    assert.ok(SSE_EVENT_NAMES.includes("hitl.updated"));
    assert.ok(SSE_EVENT_NAMES.includes("webhook.delivery"));
    assert.ok(SSE_EVENT_NAMES.includes("outbox.dlq"));
    assert.ok(SSE_EVENT_NAMES.includes("telegram.linked"));
  });
});
