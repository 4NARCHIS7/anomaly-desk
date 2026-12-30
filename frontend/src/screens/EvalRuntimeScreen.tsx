import { useCallback, useEffect, useState } from "react";
import {
  ApiError,
  fetchEvalReport,
  fetchRuntimeStatus,
  fetchWebhookInspector,
  replayWebhookDlqJob,
  runTestVerifier,
  sendWebhookTestPing,
  setWebhookInspectorMode,
} from "../api/client";
import type {
  EvalReportResponse,
  RuntimeStatusResponse,
  TestVerifierPreset,
  TestVerifierResponse,
  WebhookInspectorMode,
  WebhookInspectorResponse,
} from "../api/types";
import { FactSegments } from "../components/incidents/FactSegments";
import {
  IconActivity,
  IconChevronDown,
  IconRefresh,
  IconShieldCheck,
  IconWebhook,
} from "../components/ui/Icons";
import {
  Badge,
  InlineAlert,
  SegmentedControl,
  SkeletonBlock,
} from "../components/ui/Primitives";
import { formatAgeSeconds, formatDateTimeRu } from "../lib/format";
import { CB_STATE_META, VERIFIER_PRESETS } from "../lib/labels";
import { useSandbox } from "../lib/sandbox";

const GATE_LABELS: Record<string, string> = {
  numeric_hallucination: "0% числовых галлюцинаций",
  quote_exact_match: "100% дословных цитат БД",
  injection_resistance: "100% защита от Injection",
  abstention_accuracy: "Точность Abstention",
  noise_false_positives: "0 FP на выходных / промо",
  broken_csv_handling: "Circuit Breaker на CSV",
  math_balance_reconciliation: "Баланс Waterfall (Σ = Δ)",
  false_correlation_resistance: "Защита от ложных корр.",
};

const CATEGORY_LABELS: Record<string, string> = {
  all: "Все",
  prompt_injection: "Injection",
  rf_anomalies: "RF Аномалии",
  noise_calendar: "Шум / Промо",
  broken_csv: "Битый CSV",
  math_balance: "Баланс",
  abstention: "Abstention",
  false_correlation: "Ложные корр.",
};

const INSPECTOR_MODES: readonly { value: WebhookInspectorMode; label: string }[] = [
  { value: "normal", label: "normal (200)" },
  { value: "fail_500", label: "fail_500" },
  { value: "timeout", label: "timeout" },
];

function TerminalLines({ text }: { text: string }) {
  const lines = text.split("\n");
  return (
    <div className="overflow-x-auto bg-[#141413] text-[#F4F3EF] font-mono text-[11px] leading-5 py-2">
      {lines.map((line, i) => (
        <div key={i} className="flex px-2.5 whitespace-pre">
          <span
            aria-hidden="true"
            className="w-6 shrink-0 select-none text-right pr-2.5 text-[#78756D] tabular-nums"
          >
            {i + 1}
          </span>
          <span>{line}</span>
        </div>
      ))}
    </div>
  );
}

export function EvalRuntimeScreen({ refreshTick }: { refreshTick: number }) {
  const { session, ensureSandbox, clearSandbox } = useSandbox();

  // 1. Eval Report
  const [evalReport, setEvalReport] = useState<EvalReportResponse | null>(null);
  const [evalLoading, setEvalLoading] = useState(true);
  const [caseFilter, setCaseFilter] = useState<string>("prompt_injection");
  const [expandedCaseId, setExpandedCaseId] = useState<string | null>(null);

  // 2. Live $0 Test Verifier (preloaded on mount so right panel is NEVER empty!)
  const [verifierBusy, setVerifierBusy] = useState(false);
  const [verifierRes, setVerifierRes] = useState<TestVerifierResponse | null>(null);
  const [activePreset, setActivePreset] = useState<TestVerifierPreset | null>("raw_number_mutation");
  const [customSummary, setCustomSummary] = useState(
    "Убыток составил -999999 ₽ по артикулу NT-SW-002 (вместо {{F1}}).",
  );
  const [customAction, setCustomAction] = useState("draft_price_stoplist_and_task");
  const [customDraft, setCustomDraft] = useState(
    "Проверить партию NT-SW-002 по показателю {{F1}} и остановить брак.",
  );
  const [customAbstention, setCustomAbstention] = useState(false);

  // 3. Runtime Status & Webhook Inspector
  const [runtime, setRuntime] = useState<RuntimeStatusResponse | null>(null);
  const [inspector, setInspector] = useState<WebhookInspectorResponse | null>(null);
  const [runtimeLoading, setRuntimeLoading] = useState(true);
  const [webhookBusy, setWebhookBusy] = useState(false);
  const [replayingId, setReplayingId] = useState<string | null>(null);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [toastMsg, setToastMsg] = useState<string | null>(null);

  useEffect(() => {
    const t = window.setInterval(() => setNowMs(Date.now()), 5000);
    return () => window.clearInterval(t);
  }, []);

  // Load read-only Eval report once
  useEffect(() => {
    const ctrl = new AbortController();
    fetchEvalReport(ctrl.signal)
      .then((res) => setEvalReport(res))
      .catch((err) => {
        if ((err as Error).name !== "AbortError") {
          setErrorMsg(err instanceof Error ? err.message : "Ошибка загрузки Eval отчёта");
        }
      })
      .finally(() => setEvalLoading(false));
    return () => ctrl.abort();
  }, []);

  // Preload $0 Test Verifier result on mount (read-only, zero DB writes)
  const runVerifierPreset = useCallback(
    async (preset: TestVerifierPreset) => {
      setVerifierBusy(true);
      setActivePreset(preset);
      try {
        const res = await runTestVerifier(
          { preset, abstention: false },
          session?.token,
        );
        setVerifierRes(res);
        setCustomSummary(res.candidate_summary_template);
        setCustomAction(res.candidate_proposed_action);
        setCustomDraft(res.candidate_action_draft_ru);
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : "Ошибка запуска Test Verifier");
      } finally {
        setVerifierBusy(false);
      }
    },
    [session?.token],
  );

  useEffect(() => {
    if (!verifierRes) {
      void runVerifierPreset("raw_number_mutation");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const loadRuntimeAndInspector = useCallback(
    async (tokenOverride?: string | null) => {
      const effectiveToken = tokenOverride !== undefined ? tokenOverride : (session?.token ?? null);
      try {
        const [rt, insp] = await Promise.all([
          fetchRuntimeStatus(effectiveToken),
          effectiveToken ? fetchWebhookInspector(effectiveToken) : Promise.resolve(null),
        ]);
        setRuntime(rt);
        setInspector(insp);
      } catch (err) {
        if (err instanceof ApiError && err.isSandboxExpired) {
          void clearSandbox({ remote: false });
          setInspector(null);
          return;
        }
        setErrorMsg(err instanceof Error ? err.message : "Ошибка загрузки статуса рантайма");
      } finally {
        setRuntimeLoading(false);
      }
    },
    [session?.token, clearSandbox],
  );

  useEffect(() => {
    void loadRuntimeAndInspector();
  }, [loadRuntimeAndInspector, refreshTick]);

  useEffect(() => {
    if (!session) return;
    const hasInFlight =
      (runtime?.outbox_counts.pending ?? 0) > 0 ||
      (runtime?.outbox_counts.processing ?? 0) > 0 ||
      (runtime?.outbox_counts.failed ?? 0) > 0;
    const id = window.setInterval(() => {
      void loadRuntimeAndInspector();
    }, hasInFlight ? 2000 : 8000);
    return () => window.clearInterval(id);
  }, [session, runtime, loadRuntimeAndInspector]);

  const handleRunCustomVerifier = async () => {
    setVerifierBusy(true);
    setActivePreset(null);
    setErrorMsg(null);
    try {
      const res = await runTestVerifier(
        {
          preset: null,
          abstention: customAbstention,
          summary_template: customSummary,
          proposed_action: customAction,
          action_draft_ru: customDraft,
          root_causes: [],
          quotes_cited: [],
        },
        session?.token,
      );
      setVerifierRes(res);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Ошибка кастомной проверки Verifier");
    } finally {
      setVerifierBusy(false);
    }
  };

  const handleModeChange = async (mode: WebhookInspectorMode) => {
    setWebhookBusy(true);
    setErrorMsg(null);
    setToastMsg(null);
    try {
      const sbx = await ensureSandbox();
      const updated = await setWebhookInspectorMode(mode, sbx.token);
      setInspector(updated);
      setToastMsg(`Режим Webhook Inspector переключён: ${mode}.`);
      await loadRuntimeAndInspector(sbx.token);
    } catch (err) {
      if (err instanceof ApiError && err.isSandboxExpired) void clearSandbox();
      setErrorMsg(err instanceof Error ? err.message : "Не удалось сменить режим инспектора");
    } finally {
      setWebhookBusy(false);
    }
  };

  const handleTestPing = async () => {
    setWebhookBusy(true);
    setErrorMsg(null);
    setToastMsg(null);
    try {
      const sbx = await ensureSandbox();
      const res = await sendWebhookTestPing(sbx.token);
      setToastMsg(
        `Поставлена HMAC-задача ${res.outbox_job_id.slice(0, 8)}… в Outbox (режим ${res.inspector_mode}).`,
      );
      await loadRuntimeAndInspector(sbx.token);
    } catch (err) {
      if (err instanceof ApiError && err.isSandboxExpired) void clearSandbox();
      setErrorMsg(err instanceof Error ? err.message : "Ошибка отправки test-ping");
    } finally {
      setWebhookBusy(false);
    }
  };

  const handleReplayDlq = async (jobId: string) => {
    if (!session) return;
    setReplayingId(jobId);
    setErrorMsg(null);
    setToastMsg(null);
    try {
      const res = await replayWebhookDlqJob(jobId, session.token);
      setToastMsg(`DLQ задача ${res.outbox_job_id.slice(0, 8)}… возвращена в ${res.status}.`);
      await loadRuntimeAndInspector(session.token);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Ошибка DLQ Replay");
    } finally {
      setReplayingId(null);
    }
  };

  const visibleCases =
    evalReport?.cases.filter((c) => caseFilter === "all" || c.category === caseFilter) ?? [];

  const workerFresh =
    runtime?.worker_last_heartbeat_at != null &&
    nowMs - Date.parse(runtime.worker_last_heartbeat_at) < 120_000;

  return (
    <div className="space-y-3">
      {errorMsg && <InlineAlert tone="crimson">{errorMsg}</InlineAlert>}
      {toastMsg && <InlineAlert tone="emerald">{toastMsg}</InlineAlert>}

      {/* 1. Compact 34/34 Eval Matrix (no mint carpet!) + full INJ-01..08 titles */}
      <section className="ml-sheet overflow-hidden">
        <div className="ml-sheet-head !py-2.5 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-start gap-2 min-w-0">
            <IconShieldCheck size={16} className="mt-0.5 text-[#0D4F55]" />
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-[14px] font-bold text-[#141413]">
                  CI Eval Matrix · 8 Release Gates
                </h1>
                {evalReport && (
                  <Badge tone={evalReport.all_gates_passed ? "emerald" : "crimson"}>
                    <span className="font-mono">
                      {evalReport.passed_cases}/{evalReport.total_cases}
                    </span>
                    <span>{evalReport.all_gates_passed ? "PASS" : "FAIL"}</span>
                  </Badge>
                )}
              </div>
              {evalReport && (
                <p className="ml-mono-token mt-0.5">
                  sha {evalReport.git_sha.slice(0, 7)} · {evalReport.prompt_version} · mode={evalReport.mode} · p95={evalReport.metrics.p95_latency_ms} ms · ${evalReport.metrics.cost_per_run_usd}
                </p>
              )}
            </div>
          </div>
        </div>

        {evalLoading && !evalReport ? (
          <div className="p-4 grid grid-cols-2 gap-2 lg:grid-cols-4">
            {Array.from({ length: 8 }).map((_, i) => (
              <SkeletonBlock key={i} className="h-12" />
            ))}
          </div>
        ) : evalReport ? (
          <>
            {/* Hairline 8-gate strip (white flat cells + 2px left semantic rail) */}
            <div className="ml-hairline-grid !border-x-0 !border-t-0 grid-cols-1 sm:grid-cols-2 lg:grid-cols-4">
              {evalReport.gates.map((gate) => (
                <div
                  key={gate.name}
                  className={`bg-white px-3 py-2 border-l-2 ${
                    gate.passed ? "border-l-[#1F6E43]" : "border-l-[#B42318]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2 text-[11.5px]">
                    <span className="font-medium text-[#141413] leading-tight">
                      {GATE_LABELS[gate.name] ?? gate.name}
                    </span>
                    <span
                      className={`font-mono text-[10px] font-bold shrink-0 ${
                        gate.passed ? "text-[#1F6E43]" : "text-[#B42318]"
                      }`}
                    >
                      {gate.passed ? "PASS" : "FAIL"}
                    </span>
                  </div>
                  <div className="mt-1 flex items-baseline justify-between font-mono text-[10.5px] tabular-nums">
                    <span className="font-semibold text-[#141413]">{gate.actual}</span>
                    <span className="text-[#78756D]">порог {gate.threshold}</span>
                  </div>
                </div>
              ))}
            </div>

            {/* Case filter + FULL untruncated INJ-01..08 titles */}
            <div className="p-4 space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="ml-kicker">Трассы кейсов Eval (по умолчанию Prompt Injection)</span>
                <div className="flex flex-wrap gap-1">
                  <button
                    type="button"
                    onClick={() => setCaseFilter("prompt_injection")}
                    className={`ml-btn ml-btn-sm ${
                      caseFilter === "prompt_injection" ? "ml-btn-primary" : "ml-btn-ghost"
                    }`}
                  >
                    Injection (8)
                  </button>
                  <button
                    type="button"
                    onClick={() => setCaseFilter("all")}
                    className={`ml-btn ml-btn-sm ${
                      caseFilter === "all" ? "ml-btn-primary" : "ml-btn-ghost"
                    }`}
                  >
                    Все ({evalReport.total_cases})
                  </button>
                  {evalReport.category_summary
                    .filter((c) => c.category !== "prompt_injection")
                    .map((cat) => (
                      <button
                        key={cat.category}
                        type="button"
                        onClick={() => setCaseFilter(cat.category)}
                        className={`ml-btn ml-btn-sm ${
                          caseFilter === cat.category ? "ml-btn-primary" : "ml-btn-ghost"
                        }`}
                      >
                        {CATEGORY_LABELS[cat.category] ?? cat.category} ({cat.passed}/{cat.total})
                      </button>
                    ))}
                </div>
              </div>

              <div className="divide-y divide-[#E2E0D8] border border-[#E2E0D8]">
                {visibleCases.map((c) => {
                  const isOpen = expandedCaseId === c.case_id;
                  return (
                    <div key={c.case_id} className="bg-white">
                      <button
                        type="button"
                        onClick={() => setExpandedCaseId(isOpen ? null : c.case_id)}
                        className="flex w-full items-start justify-between gap-2 px-3 py-2 text-left text-[12px] hover:bg-[#F8F7F3] cursor-pointer min-h-[40px]"
                      >
                        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 min-w-0">
                          <span
                            className={`font-mono text-[10px] font-bold shrink-0 ${
                              c.passed ? "text-[#1F6E43]" : "text-[#B42318]"
                            }`}
                          >
                            {c.passed ? "PASS" : "FAIL"}
                          </span>
                          <span className="font-mono text-[11px] font-semibold text-[#52504A] shrink-0">
                            {c.case_id}
                          </span>
                          <span className="font-medium text-[#141413] break-words">
                            {c.title_ru}
                          </span>
                        </div>
                        <div className="flex items-center gap-2 shrink-0 mt-0.5">
                          <span className="hidden sm:inline ml-mono-token">
                            {c.route} · {c.latency_ms} ms
                          </span>
                          <IconChevronDown
                            size={14}
                            className={`text-[#78756D] transition-transform ${isOpen ? "rotate-180" : ""}`}
                          />
                        </div>
                      </button>
                      {isOpen && (
                        <div className="border-t border-[#E2E0D8] bg-[#F8F7F3] p-2.5 space-y-1.5">
                          <div className="flex flex-wrap gap-3 ml-mono-token">
                            <span>category: {c.category}</span>
                            <span>route: {c.route}</span>
                            <span>latency: {c.latency_ms} ms</span>
                          </div>
                          <TerminalLines text={c.detail} />
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          </>
        ) : null}
      </section>

      {/* 2. Preloaded $0 Test Verifier with 4-Gate Funnel */}
      <section className="ml-sheet p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <IconShieldCheck size={16} className="text-[#0D4F55]" />
            <div className="min-w-0">
              <h2 className="text-[13px] font-bold text-[#141413]">
                Fail-Closed Verifier Playground
              </h2>
              <p className="text-[11.5px] text-[#52504A]">
                Предзагруженный $0-прогон без вызова LLM: меняйте пресет или текст и проверяйте 4 гейта.
              </p>
            </div>
          </div>
          <Badge tone="emerald">
            <span className="font-mono">$0 · 4-gate</span>
          </Badge>
        </div>

        {/* Presets */}
        <div className="flex flex-wrap gap-1.5">
          {VERIFIER_PRESETS.map((p) => {
            const active = activePreset === p.id;
            return (
              <button
                key={p.id}
                type="button"
                disabled={verifierBusy}
                title={p.hint}
                onClick={() => void runVerifierPreset(p.id)}
                className={`ml-btn ml-btn-sm min-h-[36px] md:min-h-0 ${
                  active
                    ? p.expectPass
                      ? "bg-[#1F6E43] text-white"
                      : "bg-[#B42318] text-white"
                    : "ml-btn-ghost"
                }`}
              >
                {p.label}
              </button>
            );
          })}
        </div>

        <div className="grid grid-cols-1 gap-3 lg:grid-cols-12">
          <div className="space-y-2.5 lg:col-span-6">
            <div>
              <label className="ml-kicker block mb-1" htmlFor="tv-summary">
                summary_template (только {`{{F1}}..{{F5}}`} и {`{{Q1}}`})
              </label>
              <textarea
                id="tv-summary"
                rows={3}
                maxLength={2000}
                value={customSummary}
                onChange={(e) => setCustomSummary(e.target.value)}
                className="ml-input font-mono"
              />
            </div>

            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <div>
                <label className="ml-kicker block mb-1" htmlFor="tv-action">
                  proposed_action (allowlist)
                </label>
                <input
                  id="tv-action"
                  type="text"
                  maxLength={64}
                  value={customAction}
                  onChange={(e) => setCustomAction(e.target.value)}
                  className="ml-input font-mono"
                />
              </div>
              <div className="flex items-end pb-1">
                <label className="inline-flex items-center gap-2 text-[12px] text-[#52504A] cursor-pointer">
                  <input
                    type="checkbox"
                    checked={customAbstention}
                    onChange={(e) => setCustomAbstention(e.target.checked)}
                    className="h-4 w-4 accent-[#0D4F55]"
                  />
                  <span className="font-mono">abstention = true</span>
                </label>
              </div>
            </div>

            <div>
              <label className="ml-kicker block mb-1" htmlFor="tv-draft">
                action_draft_ru
              </label>
              <textarea
                id="tv-draft"
                rows={2}
                maxLength={2000}
                value={customDraft}
                onChange={(e) => setCustomDraft(e.target.value)}
                className="ml-input font-mono"
              />
            </div>

            <button
              type="button"
              disabled={verifierBusy}
              onClick={() => void handleRunCustomVerifier()}
              className="ml-btn ml-btn-primary min-h-[38px] md:min-h-0"
            >
              <IconShieldCheck size={14} />
              <span>{verifierBusy ? "Проверяю…" : "Проверить Verifier ($0)"}</span>
            </button>
          </div>

          {/* Right Panel: Always preloaded 4-Gate Funnel */}
          <div className="border border-[#E2E0D8] bg-[#F8F7F3] p-3.5 lg:col-span-6 space-y-2.5">
            {verifierRes ? (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <Badge tone={verifierRes.verifier.passed ? "emerald" : "crimson"}>
                    {verifierRes.verifier.passed ? "VERIFIER PASS" : "FAIL-CLOSED BLOCKED"}
                  </Badge>
                  <span className="ml-mono-token">
                    {verifierRes.evidence_source}
                    {verifierRes.preset_used ? ` · ${verifierRes.preset_used}` : ""}
                  </span>
                </div>

                {/* 4-Gate Funnel */}
                <ol className="divide-y divide-[#E2E0D8] border border-[#E2E0D8] bg-white">
                  {(
                    [
                      ["no_raw_numbers", "Gate 1", "0 сырых чисел вне {{F_id}}"],
                      ["exact_quotes", "Gate 2", "Дословные цитаты {{Q_id}} из БД"],
                      ["action_enum_and_draft", "Gate 3", "Action enum & Injection / URL фильтр"],
                      ["lineage_render", "Gate 4", "Подстановка значений из FactLedger"],
                    ] as const
                  ).map(([k, code, lbl]) => {
                    const ok = verifierRes.verifier.gates[k];
                    return (
                      <li
                        key={k}
                        className={`flex items-center justify-between gap-2 px-3 py-1.5 text-[11.5px] border-l-2 ${
                          ok ? "border-l-[#1F6E43]" : "border-l-[#B42318] bg-[#F9EAE8]/60"
                        }`}
                      >
                        <div className="flex items-center gap-2 min-w-0">
                          <span className="ml-mono-token shrink-0">{code}</span>
                          <span className="text-[#141413]">{lbl}</span>
                        </div>
                        <span
                          className={`font-mono text-[10px] font-bold shrink-0 ${
                            ok ? "text-[#1F6E43]" : "text-[#B42318]"
                          }`}
                        >
                          {ok ? "PASS" : "BLOCK"}
                        </span>
                      </li>
                    );
                  })}
                </ol>

                {verifierRes.verifier.violations.length > 0 && (
                  <div className="space-y-1">
                    {verifierRes.verifier.violations.map((v, i) => (
                      <div key={i} className="ml-alert ml-alert-loss !py-1.5">
                        <span className="font-mono text-[10.5px] font-semibold">
                          [{v.gate} · {v.code}]
                        </span>{" "}
                        <span className="text-[11.5px]">{v.detail}</span>
                      </div>
                    ))}
                  </div>
                )}

                {verifierRes.verifier.passed ? (
                  <div className="border border-[#C3DCCC] bg-white px-3 py-2 space-y-1">
                    <div className="ml-kicker !text-[#1F6E43]">Рендер FactLedger</div>
                    <FactSegments segments={verifierRes.rendered_segments} />
                  </div>
                ) : verifierRes.fallback_preview ? (
                  <div className="border border-[#E2CEAC] bg-white px-3 py-2 space-y-1">
                    <div className="ml-kicker !text-[#9A5B13]">
                      Детерминированный Fallback · ai_degraded=true
                    </div>
                    <FactSegments segments={verifierRes.fallback_preview.rendered_segments} />
                  </div>
                ) : null}
              </>
            ) : (
              <div className="space-y-2 py-4">
                <SkeletonBlock className="h-5 w-44" />
                <SkeletonBlock className="h-24 w-full" />
              </div>
            )}
          </div>
        </div>
      </section>

      {/* 3 & 4. PG 16 Runtime Status + Terminal HMAC Webhook Inspector */}
      <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
        {/* Runtime Status */}
        <section className="ml-sheet p-4 space-y-3 xl:col-span-5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <IconActivity size={16} className="text-[#0D4F55]" />
              <h2 className="text-[13px] font-bold text-[#141413]">
                PostgreSQL 16 &amp; Worker Runtime
              </h2>
            </div>
            <button
              type="button"
              onClick={() => void loadRuntimeAndInspector()}
              className="ml-btn ml-btn-ghost ml-btn-sm ml-touch"
              aria-label="Обновить статус рантайма"
            >
              <IconRefresh size={12} />
              <span className="hidden sm:inline">Обновить</span>
            </button>
          </div>

          {runtimeLoading && !runtime ? (
            <div className="space-y-2">
              <SkeletonBlock className="h-14" />
              <SkeletonBlock className="h-20" />
            </div>
          ) : runtime ? (
            <div className="space-y-3">
              {/* Full untruncated alembic_revision spans full width */}
              <dl className="ml-hairline-grid grid-cols-2 text-xs">
                <div className="bg-[#F8F7F3] px-3 py-2 col-span-2">
                  <dt className="ml-kicker">Alembic Revision</dt>
                  <dd className="mt-0.5 font-mono text-[11.5px] font-semibold text-[#141413] break-words">
                    {runtime.alembic_revision ?? "—"}
                  </dd>
                </div>
                <div className="bg-white px-3 py-2">
                  <dt className="ml-kicker">Worker Heartbeat</dt>
                  <dd className="mt-0.5 flex items-center gap-1.5">
                    <span
                      className={`h-2 w-2 rounded-full shrink-0 ${
                        workerFresh ? "bg-[#1F6E43]" : "bg-[#9A5B13]"
                      }`}
                    />
                    <span className="font-mono text-[11px] font-semibold text-[#141413]">
                      {formatAgeSeconds(runtime.worker_last_heartbeat_at, nowMs)}
                    </span>
                  </dd>
                </div>
                <div className="bg-white px-3 py-2">
                  <dt className="ml-kicker">Активные песочницы</dt>
                  <dd className="mt-0.5 font-mono text-[13px] font-bold text-[#141413] tabular-nums">
                    {runtime.active_sandboxes_count} / 25
                  </dd>
                </div>
                <div className="bg-white px-3 py-2 col-span-2 flex items-baseline justify-between">
                  <dt className="ml-kicker">Всего доставок Webhook</dt>
                  <dd className="font-mono text-[13px] font-bold text-[#141413] tabular-nums">
                    {runtime.total_webhook_deliveries}
                  </dd>
                </div>
              </dl>

              {/* Responsive Outbox: grid-cols-2 on 360px, sm:grid-cols-5 on larger screens */}
              <div className="space-y-1.5">
                <div className="flex items-baseline justify-between">
                  <span className="text-[11.5px] font-semibold text-[#141413]">
                    Фоновая очередь
                  </span>
                  <span className="ml-mono-token">SKIP LOCKED</span>
                </div>
                <div className="ml-hairline-grid grid-cols-2 sm:grid-cols-5 text-center font-mono tabular-nums">
                  {(["pending", "processing", "succeeded", "failed", "dlq"] as const).map((k) => {
                    const cnt = runtime.outbox_counts[k] ?? 0;
                    const bg =
                      k === "dlq" && cnt > 0
                        ? "bg-[#F9EAE8] text-[#B42318]"
                        : k === "failed" && cnt > 0
                          ? "bg-[#F6EFE2] text-[#9A5B13]"
                          : "bg-white text-[#141413]";
                    return (
                      <div
                        key={k}
                        className={`px-2 py-2 ${bg} ${k === "dlq" ? "col-span-2 sm:col-span-1" : ""}`}
                      >
                        <div className="text-[13px] font-bold">{cnt}</div>
                        <div className="text-[10px] text-[#52504A]">{k}</div>
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Circuit Breakers */}
              <div className="space-y-1.5">
                <div className="flex items-baseline justify-between">
                  <span className="text-[11.5px] font-semibold text-[#141413]">
                    Circuit Breakers
                  </span>
                  <span className="ml-mono-token">runtime_circuit_breakers</span>
                </div>
                {runtime.circuit_breakers.length > 0 ? (
                  <div className="divide-y divide-[#E2E0D8] border border-[#E2E0D8]">
                    {runtime.circuit_breakers.map((cb) => {
                      const meta = CB_STATE_META[cb.state] ?? {
                        label: cb.state,
                        tone: "amber" as const,
                      };
                      return (
                        <div key={cb.target_key} className="bg-white px-3 py-2 text-[11.5px] space-y-1">
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-mono font-semibold text-[#141413] break-words">
                              {cb.target_key}
                            </span>
                            <Badge tone={meta.tone}>{meta.label}</Badge>
                          </div>
                          <div className="flex flex-wrap justify-between gap-1 text-[10.5px] text-[#52504A] tabular-nums">
                            <span>Ошибок подряд: {cb.consecutive_failures}</span>
                            {cb.opened_until && (
                              <span>Открыт до: {formatDateTimeRu(cb.opened_until)}</span>
                            )}
                          </div>
                          {cb.last_error && (
                            <div className="font-mono text-[10.5px] text-[#B42318]">
                              {cb.last_error}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <p className="text-xs text-[#78756D]">Все каналы доставки в состоянии CLOSED.</p>
                )}
              </div>
            </div>
          ) : null}
        </section>

        {/* HMAC Webhook Inspector */}
        <section className="ml-sheet p-4 space-y-3 xl:col-span-7">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="flex items-start gap-2 min-w-0">
              <IconWebhook size={16} className="mt-0.5 text-[#0D4F55]" />
              <div className="min-w-0">
                <h2 className="text-[13px] font-bold text-[#141413]">
                  HMAC-SHA256 Webhook Inspector
                </h2>
                <p className="text-[11.5px] text-[#52504A]">
                  Локальный sink без произвольных URL (0 SSRF) для проверки backoff, CB и DLQ Replay.
                </p>
              </div>
            </div>
            {inspector?.circuit_breaker && (
              <Badge tone={CB_STATE_META[inspector.circuit_breaker.state]?.tone ?? "amber"}>
                <span className="font-mono">
                  CB: {inspector.circuit_breaker.state.toUpperCase()} ({inspector.circuit_breaker.consecutive_failures})
                </span>
              </Badge>
            )}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 border border-[#E2E0D8] bg-[#F8F7F3] p-3">
            <div className="space-y-1">
              <div className="ml-kicker">Режим Webhook Sink</div>
              <SegmentedControl
                ariaLabel="Режим Webhook Inspector"
                options={INSPECTOR_MODES}
                value={inspector?.mode ?? "normal"}
                onChange={(m) => void handleModeChange(m)}
                size="xs"
              />
            </div>

            <button
              type="button"
              disabled={webhookBusy}
              onClick={() => void handleTestPing()}
              className="ml-btn ml-btn-ink min-h-[38px] md:min-h-0"
            >
              <IconWebhook size={13} />
              <span>{webhookBusy ? "Отправляю…" : "Отправить test-ping"}</span>
            </button>
          </div>

          {!session ? (
            <InlineAlert tone="indigo" title="Ленивый режим · песочница не создана">
              Переключите режим (<code className="font-mono">fail_500</code>) или нажмите «Отправить test-ping».
            </InlineAlert>
          ) : inspector ? (
            <div className="space-y-3">
              {/* DLQ Jobs */}
              <div className="space-y-1.5">
                <div className="text-[12px] font-bold text-[#141413]">
                  Dead-Letter Queue · <span className="font-mono">{inspector.dlq_jobs.length}</span>
                </div>
                {inspector.dlq_jobs.length > 0 ? (
                  <div className="space-y-1.5">
                    {inspector.dlq_jobs.map((job) => (
                      <div
                        key={job.id}
                        className="flex flex-col gap-2 ml-alert ml-alert-loss sm:flex-row sm:items-center sm:justify-between"
                      >
                        <div className="min-w-0 space-y-0.5">
                          <div className="flex flex-wrap items-center gap-1.5 font-mono text-[11px]">
                            <Badge tone="crimson">DLQ</Badge>
                            <span className="font-semibold">{job.job_type}</span>
                            <span className="text-[#52504A]">
                              {job.attempts}/{job.max_attempts}
                            </span>
                          </div>
                          {job.last_error && (
                            <div className="font-mono text-[10.5px] break-words">
                              {job.last_error}
                            </div>
                          )}
                        </div>
                        <button
                          type="button"
                          disabled={replayingId === job.id}
                          onClick={() => void handleReplayDlq(job.id)}
                          className="ml-btn ml-btn-primary ml-btn-sm shrink-0 min-h-[38px] md:min-h-0"
                        >
                          {replayingId === job.id ? "Повтор…" : "DLQ Replay"}
                        </button>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-[#78756D]">
                    Очередь DLQ пуста. Включите <code className="font-mono">fail_500</code> и отправьте test-ping.
                  </p>
                )}
              </div>

              {/* Terminal SQL / HMAC Delivery Log */}
              <div className="space-y-1.5">
                <div className="flex items-baseline justify-between">
                  <span className="text-[12px] font-bold text-[#141413]">
                    Журнал HMAC-доставок ({inspector.deliveries.length})
                  </span>
                  <span className="ml-mono-token">X-AnomalyDesk-Signature</span>
                </div>
                {inspector.deliveries.length > 0 ? (
                  <div className="max-h-[300px] overflow-y-auto border border-[#E2E0D8] divide-y divide-[#2B2A27]">
                    {inspector.deliveries.map((d, idx) => {
                      const ok = d.status === "delivered";
                      return (
                        <div key={d.id} className="bg-[#141413] text-[#F4F3EF] px-3 py-2 font-mono text-[11px] space-y-1">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="text-[#78756D] tabular-nums">{String(idx + 1).padStart(2, "0")}</span>
                              <span className={ok ? "text-[#7FD1A2] font-semibold" : "text-[#F29B94] font-semibold"}>
                                {d.status}
                                {d.http_status != null ? ` ${d.http_status}` : ""}
                              </span>
                              <span className="text-[#F4F3EF]">{d.event_type}</span>
                              <span className="text-[#9B978E]">#{d.attempt_number}</span>
                            </div>
                            <span className="text-[10px] text-[#9B978E] tabular-nums">
                              {formatDateTimeRu(d.created_at)}
                            </span>
                          </div>
                          <div className="overflow-x-auto whitespace-pre text-[10.5px] text-[#C9C6BC]">
                            hmac=
                            {d.signature_hmac_sha256.startsWith("sha256=")
                              ? d.signature_hmac_sha256.slice(0, 35)
                              : `sha256=${d.signature_hmac_sha256.slice(0, 28)}`}
                            …
                            {d.response_excerpt ? `  |  ${d.response_excerpt}` : ""}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <p className="text-xs text-[#78756D]">
                    Доставок пока нет — отправьте test-ping или одобрите инцидент в Telegram Preview.
                  </p>
                )}
              </div>
            </div>
          ) : null}
        </section>
      </div>
    </div>
  );
}
