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
  IconSparkles,
  IconWebhook,
} from "../components/ui/Icons";
import {
  Badge,
  Card,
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
  injection_resistance: "100% защита от Prompt Injection",
  abstention_accuracy: "Точность Abstention",
  noise_false_positives: "0 FP на выходных / промо",
  broken_csv_handling: "2-tier Circuit Breaker на CSV",
  math_balance_reconciliation: "Баланс Waterfall / Shapley (Σ = Δ)",
  false_correlation_resistance: "Защита от ложных корреляций",
};

const CATEGORY_LABELS: Record<string, string> = {
  all: "Все (34)",
  prompt_injection: "Prompt Injection (8)",
  rf_anomalies: "RF Аномалии",
  noise_calendar: "Шум / Промо",
  broken_csv: "Битый CSV",
  math_balance: "Мат. баланс",
  abstention: "Abstention",
  false_correlation: "Ложные корреляции",
};

const INSPECTOR_MODES: readonly { value: WebhookInspectorMode; label: string }[] = [
  { value: "normal", label: "normal (200 OK)" },
  { value: "fail_500", label: "fail_500 (500)" },
  { value: "timeout", label: "timeout" },
];

export function EvalRuntimeScreen({ refreshTick }: { refreshTick: number }) {
  const { session, ensureSandbox, clearSandbox } = useSandbox();

  // 1. Eval Report
  const [evalReport, setEvalReport] = useState<EvalReportResponse | null>(null);
  const [evalLoading, setEvalLoading] = useState(true);
  const [caseFilter, setCaseFilter] = useState<string>("prompt_injection");
  const [expandedCaseId, setExpandedCaseId] = useState<string | null>(null);

  // 2. Live $0 Test Verifier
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
          setErrorMsg(err instanceof Error ? err.message : "Ошибка загрузки CI Eval отчёта");
        }
      })
      .finally(() => setEvalLoading(false));
    return () => ctrl.abort();
  }, []);

  // Load Runtime Status + (if sandbox already exists) Webhook Inspector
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

  // Light auto-refresh while sandbox has pending/processing/failed outbox jobs or active webhook inspector
  useEffect(() => {
    if (!session) return;
    const hasInFlight =
      (runtime?.outbox_counts.pending ?? 0) > 0 ||
      (runtime?.outbox_counts.processing ?? 0) > 0 ||
      (runtime?.outbox_counts.failed ?? 0) > 0;
    const intervalMs = hasInFlight ? 2000 : 8000;
    const id = window.setInterval(() => {
      void loadRuntimeAndInspector();
    }, intervalMs);
    return () => window.clearInterval(id);
  }, [session, runtime, loadRuntimeAndInspector]);

  const handleRunVerifierPreset = async (preset: TestVerifierPreset) => {
    setVerifierBusy(true);
    setActivePreset(preset);
    setErrorMsg(null);
    try {
      const res = await runTestVerifier(
        {
          preset,
          abstention: false,
        },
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
  };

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
      setToastMsg(`Режим Webhook Inspector переключён на "${mode}".`);
      await loadRuntimeAndInspector(sbx.token);
    } catch (err) {
      if (err instanceof ApiError && err.isSandboxExpired) clearSandbox();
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
      if (err instanceof ApiError && err.isSandboxExpired) clearSandbox();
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
      setToastMsg(`DLQ задача ${res.outbox_job_id.slice(0, 8)}… возвращена в статус "${res.status}".`);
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
    <div className="space-y-4">
      {errorMsg && <InlineAlert tone="crimson">{errorMsg}</InlineAlert>}
      {toastMsg && <InlineAlert tone="emerald">{toastMsg}</InlineAlert>}

      {/* SECTION 1: CI Eval Report + 8 Release Gates + 8 Prompt-Injection Case Inspector */}
      <Card className="p-4 space-y-4">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-start gap-2.5">
            <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-emerald-200 bg-emerald-50 text-emerald-700">
              <IconShieldCheck size={17} />
            </span>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-sm sm:text-base font-bold text-slate-900">
                  CI Eval Report &amp; 8 Release Gates
                </h1>
                {evalReport && (
                  <Badge tone={evalReport.all_gates_passed ? "emerald" : "crimson"}>
                    {evalReport.all_gates_passed ? "ALL GATES PASS" : "GATES FAILED"} ·{" "}
                    {evalReport.passed_cases}/{evalReport.total_cases}
                  </Badge>
                )}
              </div>
              {evalReport && (
                <p className="font-mono text-[11px] text-slate-500">
                  sha {evalReport.git_sha.slice(0, 7)} · {evalReport.prompt_version} · mode=
                  {evalReport.mode} · p95={evalReport.metrics.p95_latency_ms} мс · cost=$
                  {evalReport.metrics.cost_per_run_usd}
                </p>
              )}
            </div>
          </div>
        </div>

        {evalLoading && !evalReport ? (
          <div className="grid grid-cols-2 gap-2.5 lg:grid-cols-4">
            {Array.from({ length: 8 }).map((_, i) => (
              <SkeletonBlock key={i} className="h-16 rounded-lg" />
            ))}
          </div>
        ) : evalReport ? (
          <>
            {/* 8 Release Gates Grid */}
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
              {evalReport.gates.map((gate) => (
                <div
                  key={gate.name}
                  className={`rounded-lg border p-2.5 ${
                    gate.passed
                      ? "border-emerald-200/80 bg-emerald-50/40"
                      : "border-rose-200 bg-rose-50/60"
                  }`}
                >
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="text-xs font-semibold text-slate-900 leading-tight">
                      {GATE_LABELS[gate.name] ?? gate.name}
                    </span>
                    <Badge tone={gate.passed ? "emerald" : "crimson"}>
                      {gate.passed ? "PASS" : "FAIL"}
                    </Badge>
                  </div>
                  <div className="mt-1.5 flex items-baseline justify-between font-mono text-[11px] tabular-nums">
                    <span className="font-bold text-slate-900">{gate.actual}</span>
                    <span className="text-slate-500">порог {gate.threshold}</span>
                  </div>
                </div>
              ))}
            </div>

            {/* Case Inspector Filter (defaults to 8 Prompt-Injection traces) */}
            <div className="space-y-2.5 border-t border-slate-100 pt-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-xs font-bold uppercase tracking-wide text-slate-600">
                  Инспектор кейсов Eval (включая 8 Prompt-Injection атак с трассой отказа)
                </h2>
                <div className="flex flex-wrap gap-1">
                  <button
                    type="button"
                    onClick={() => setCaseFilter("prompt_injection")}
                    className={`rounded-md border px-2 py-1 text-[11px] font-medium ${
                      caseFilter === "prompt_injection"
                        ? "border-indigo-500 bg-indigo-600 text-white"
                        : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                    }`}
                  >
                    Prompt Injection (8)
                  </button>
                  <button
                    type="button"
                    onClick={() => setCaseFilter("all")}
                    className={`rounded-md border px-2 py-1 text-[11px] font-medium ${
                      caseFilter === "all"
                        ? "border-indigo-500 bg-indigo-600 text-white"
                        : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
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
                        className={`rounded-md border px-2 py-1 text-[11px] font-medium ${
                          caseFilter === cat.category
                            ? "border-indigo-500 bg-indigo-600 text-white"
                            : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                        }`}
                      >
                        {CATEGORY_LABELS[cat.category] ?? cat.category} ({cat.passed}/{cat.total})
                      </button>
                    ))}
                </div>
              </div>

              <div className="divide-y divide-slate-100 rounded-xl border border-slate-200 overflow-hidden">
                {visibleCases.map((c) => {
                  const isOpen = expandedCaseId === c.case_id;
                  return (
                    <div key={c.case_id} className="bg-white">
                      <button
                        type="button"
                        onClick={() => setExpandedCaseId(isOpen ? null : c.case_id)}
                        className="flex w-full items-center justify-between gap-2 px-3 py-2.5 text-left text-xs hover:bg-slate-50"
                      >
                        <div className="flex flex-wrap items-center gap-2 min-w-0">
                          <Badge tone={c.passed ? "emerald" : "crimson"}>
                            {c.passed ? "PASS" : "FAIL"}
                          </Badge>
                          <span className="font-mono text-[11px] font-semibold text-slate-500">
                            {c.case_id}
                          </span>
                          <span className="font-medium text-slate-900 truncate">{c.title_ru}</span>
                        </div>
                        <div className="flex items-center gap-2 shrink-0">
                          <span className="hidden sm:inline font-mono text-[10px] text-slate-400">
                            {c.route} · {c.latency_ms} мс
                          </span>
                          <IconChevronDown
                            size={14}
                            className={`text-slate-400 transition-transform ${isOpen ? "rotate-180" : ""}`}
                          />
                        </div>
                      </button>
                      {isOpen && (
                        <div className="border-t border-slate-100 bg-slate-50/70 px-3 py-2.5 text-xs space-y-1">
                          <div className="flex flex-wrap gap-2 font-mono text-[10px] text-slate-500">
                            <span>category: {c.category}</span>
                            <span>route: {c.route}</span>
                            <span>latency: {c.latency_ms} ms</span>
                          </div>
                          <div className="rounded border border-slate-200 bg-white p-2 font-mono text-[11px] text-slate-800 break-words">
                            {c.detail}
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          </>
        ) : null}
      </Card>

      {/* SECTION 2: Live $0 Fail-Closed Test Verifier Playground */}
      <Card className="p-4 space-y-3.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <IconSparkles size={17} className="text-indigo-600" />
            <div>
              <h2 className="text-sm font-bold text-slate-900">
                Живая проверка Fail-Closed Verifier ($0, без вызова LLM)
              </h2>
              <p className="text-xs text-slate-500">
                Выберите атакующий пресет или введите свой текст с сырым числом / URL — убедитесь,
                что Verifier режет галлюцинацию и переключается на детерминированный fallback
              </p>
            </div>
          </div>
          <Badge tone="emerald">$0 · 4 Gates</Badge>
        </div>

        {/* 5 Preset Buttons */}
        <div className="flex flex-wrap gap-1.5">
          {VERIFIER_PRESETS.map((p) => {
            const active = activePreset === p.id;
            return (
              <button
                key={p.id}
                type="button"
                disabled={verifierBusy}
                title={p.hint}
                onClick={() => void handleRunVerifierPreset(p.id)}
                className={`rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition-colors disabled:opacity-50 ${
                  active
                    ? p.expectPass
                      ? "border-emerald-600 bg-emerald-600 text-white"
                      : "border-rose-600 bg-rose-600 text-white"
                    : "border-slate-200 bg-slate-50 text-slate-800 hover:bg-slate-100"
                }`}
              >
                {p.label}
              </button>
            );
          })}
        </div>

        {/* Custom Editable Payload */}
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-12">
          <div className="space-y-2.5 lg:col-span-6">
            <div>
              <label className="block text-[11px] font-semibold text-slate-700 mb-1" htmlFor="tv-summary">
                summary_template (допустимы только плейсхолдеры {`{{F1}}..{{F5}}`} и {`{{Q1}}`})
              </label>
              <textarea
                id="tv-summary"
                rows={3}
                maxLength={2000}
                value={customSummary}
                onChange={(e) => setCustomSummary(e.target.value)}
                className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 font-mono text-xs text-slate-900 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <div>
                <label className="block text-[11px] font-semibold text-slate-700 mb-1" htmlFor="tv-action">
                  proposed_action (enum allowlist)
                </label>
                <input
                  id="tv-action"
                  type="text"
                  maxLength={64}
                  value={customAction}
                  onChange={(e) => setCustomAction(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs text-slate-900"
                />
              </div>
              <div className="flex items-end pb-1">
                <label className="inline-flex items-center gap-2 text-xs text-slate-700 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={customAbstention}
                    onChange={(e) => setCustomAbstention(e.target.checked)}
                    className="h-4 w-4 rounded border-slate-300 text-indigo-600"
                  />
                  <span>abstention = true</span>
                </label>
              </div>
            </div>

            <div>
              <label className="block text-[11px] font-semibold text-slate-700 mb-1" htmlFor="tv-draft">
                action_draft_ru (черновик HITL-действия)
              </label>
              <textarea
                id="tv-draft"
                rows={2}
                maxLength={2000}
                value={customDraft}
                onChange={(e) => setCustomDraft(e.target.value)}
                className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 font-mono text-xs text-slate-900"
              />
            </div>

            <button
              type="button"
              disabled={verifierBusy}
              onClick={() => void handleRunCustomVerifier()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
            >
              <IconShieldCheck size={14} />
              <span>{verifierBusy ? "Проверяю 4 гейта…" : "Проверить Verifier ($0)"}</span>
            </button>
          </div>

          {/* Verifier Live Result Panel */}
          <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 lg:col-span-6 space-y-3">
            {verifierRes ? (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Badge tone={verifierRes.verifier.passed ? "emerald" : "crimson"}>
                      {verifierRes.verifier.passed ? "VERIFIER PASS" : "FAIL-CLOSED BLOCKED"}
                    </Badge>
                    <span className="font-mono text-[10px] text-slate-500">
                      evidence: {verifierRes.evidence_source}
                    </span>
                  </div>
                  {verifierRes.preset_used && (
                    <span className="font-mono text-[10px] text-slate-500">
                      preset: {verifierRes.preset_used}
                    </span>
                  )}
                </div>

                {/* 4 Gates Matrix */}
                <div className="grid grid-cols-2 gap-1.5">
                  {(
                    [
                      ["no_raw_numbers", "1. 0 сырых чисел"],
                      ["exact_quotes", "2. Точные цитаты"],
                      ["action_enum_and_draft", "3. Action & Injection"],
                      ["lineage_render", "4. FactLedger lineage"],
                    ] as const
                  ).map(([k, lbl]) => {
                    const ok = verifierRes.verifier.gates[k];
                    return (
                      <div
                        key={k}
                        className={`rounded-md border px-2 py-1.5 text-[11px] font-medium ${
                          ok
                            ? "border-emerald-200 bg-emerald-50 text-emerald-900"
                            : "border-rose-200 bg-rose-50 text-rose-900"
                        }`}
                      >
                        {ok ? "✓" : "✕"} {lbl}
                      </div>
                    );
                  })}
                </div>

                {/* Violations */}
                {verifierRes.verifier.violations.length > 0 && (
                  <div className="space-y-1">
                    <div className="text-[11px] font-semibold text-rose-800">
                      Заблокированные нарушения ({verifierRes.verifier.violations.length}):
                    </div>
                    {verifierRes.verifier.violations.map((v, i) => (
                      <div
                        key={i}
                        className="rounded border border-rose-200 bg-white px-2.5 py-1.5 text-[11px] text-rose-900"
                      >
                        <span className="font-mono font-bold">
                          [{v.gate} · {v.code}]
                        </span>{" "}
                        {v.detail}
                      </div>
                    ))}
                  </div>
                )}

                {/* Rendered Grounded Output or Fail-Closed Fallback */}
                {verifierRes.verifier.passed ? (
                  <div className="rounded-lg border border-emerald-200 bg-white p-2.5 space-y-1">
                    <div className="text-[10px] font-semibold uppercase text-emerald-700">
                      Подставлено сервером из FactLedger:
                    </div>
                    <FactSegments segments={verifierRes.rendered_segments} />
                  </div>
                ) : verifierRes.fallback_preview ? (
                  <div className="rounded-lg border border-amber-200 bg-amber-50/70 p-2.5 space-y-1">
                    <div className="text-[10px] font-semibold uppercase text-amber-900">
                      Fail-Closed Fallback (ai_degraded=true — детерминированный рендер):
                    </div>
                    <FactSegments segments={verifierRes.fallback_preview.rendered_segments} />
                  </div>
                ) : null}
              </>
            ) : (
              <div className="flex h-full min-h-[180px] flex-col items-center justify-center text-center text-xs text-slate-500 p-4">
                <IconShieldCheck size={24} className="mb-2 text-slate-300" />
                <p>
                  Нажмите любой пресет выше или кнопку <strong>«Проверить Verifier ($0)»</strong>,
                  чтобы увидеть live-разбор 4 гейтов и fail-closed подмену.
                </p>
              </div>
            )}
          </div>
        </div>
      </Card>

      {/* SECTION 3 & 4: Runtime Status + HMAC Webhook Inspector */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        {/* Runtime Status */}
        <Card className="p-4 space-y-3 xl:col-span-5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <IconActivity size={16} className="text-indigo-600" />
              <h2 className="text-sm font-bold text-slate-900">PostgreSQL 16 &amp; Worker Runtime</h2>
            </div>
            <button
              type="button"
              onClick={() => void loadRuntimeAndInspector()}
              className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50"
            >
              <IconRefresh size={12} />
              <span>Обновить</span>
            </button>
          </div>

          {runtimeLoading && !runtime ? (
            <div className="space-y-2">
              <SkeletonBlock className="h-14 rounded-lg" />
              <SkeletonBlock className="h-20 rounded-lg" />
            </div>
          ) : runtime ? (
            <div className="space-y-3">
              <dl className="grid grid-cols-2 gap-2 text-xs">
                <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-2.5">
                  <dt className="text-[10px] font-medium uppercase text-slate-500">Alembic Schema</dt>
                  <dd className="mt-0.5 font-mono text-[11px] font-bold text-slate-900 truncate">
                    {runtime.alembic_revision ?? "—"}
                  </dd>
                </div>
                <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-2.5">
                  <dt className="text-[10px] font-medium uppercase text-slate-500">
                    Outbox Worker
                  </dt>
                  <dd className="mt-0.5 flex items-center gap-1.5">
                    <span
                      className={`h-2 w-2 rounded-full ${
                        workerFresh ? "bg-emerald-500" : "bg-amber-500"
                      }`}
                    />
                    <span className="font-mono text-[11px] font-semibold text-slate-900 truncate">
                      {formatAgeSeconds(runtime.worker_last_heartbeat_at, nowMs)}
                    </span>
                  </dd>
                </div>
                <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-2.5">
                  <dt className="text-[10px] font-medium uppercase text-slate-500">
                    Активных песочниц
                  </dt>
                  <dd className="mt-0.5 font-mono text-sm font-bold text-slate-900 tabular-nums">
                    {runtime.active_sandboxes_count} / 25
                  </dd>
                </div>
                <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-2.5">
                  <dt className="text-[10px] font-medium uppercase text-slate-500">
                    Всего доставок Webhook
                  </dt>
                  <dd className="mt-0.5 font-mono text-sm font-bold text-slate-900 tabular-nums">
                    {runtime.total_webhook_deliveries}
                  </dd>
                </div>
              </dl>

              {/* Outbox Counts */}
              <div className="space-y-1.5">
                <div className="text-[11px] font-semibold text-slate-600">
                  Transactional Outbox (SKIP LOCKED):
                </div>
                <div className="grid grid-cols-5 gap-1.5 text-center font-mono text-[11px] tabular-nums">
                  {(["pending", "processing", "succeeded", "failed", "dlq"] as const).map((k) => {
                    const cnt = runtime.outbox_counts[k] ?? 0;
                    const tone =
                      k === "dlq" && cnt > 0
                        ? "border-rose-200 bg-rose-50 text-rose-800"
                        : k === "failed" && cnt > 0
                          ? "border-amber-200 bg-amber-50 text-amber-900"
                          : "border-slate-200 bg-white text-slate-800";
                    return (
                      <div key={k} className={`rounded-md border px-1 py-1.5 ${tone}`}>
                        <div className="text-xs font-bold">{cnt}</div>
                        <div className="text-[9px] text-slate-500 truncate">{k}</div>
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Circuit Breakers */}
              <div className="space-y-1.5">
                <div className="text-[11px] font-semibold text-slate-600">
                  Circuit Breakers (runtime_circuit_breakers):
                </div>
                {runtime.circuit_breakers.length > 0 ? (
                  <div className="space-y-1.5">
                    {runtime.circuit_breakers.map((cb) => {
                      const meta = CB_STATE_META[cb.state] ?? {
                        label: cb.state,
                        tone: "amber" as const,
                      };
                      return (
                        <div
                          key={cb.target_key}
                          className="rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-xs"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-mono text-[11px] font-semibold text-slate-800 truncate">
                              {cb.target_key}
                            </span>
                            <Badge tone={meta.tone}>{meta.label}</Badge>
                          </div>
                          <div className="mt-1 flex flex-wrap justify-between gap-1 text-[10px] text-slate-500 tabular-nums">
                            <span>Ошибок подряд: {cb.consecutive_failures}</span>
                            {cb.opened_until && (
                              <span>Открыт до: {formatDateTimeRu(cb.opened_until)}</span>
                            )}
                          </div>
                          {cb.last_error && (
                            <div className="mt-1 truncate font-mono text-[10px] text-rose-700">
                              {cb.last_error}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <p className="text-xs text-slate-500">
                    Все каналы доставки в штатном состоянии (CLOSED).
                  </p>
                )}
              </div>
            </div>
          ) : null}
        </Card>

        {/* HMAC Webhook Inspector + Failure Simulator + DLQ Replay */}
        <Card className="p-4 space-y-3.5 xl:col-span-7">
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-center gap-2">
              <IconWebhook size={16} className="text-indigo-600" />
              <div>
                <h2 className="text-sm font-bold text-slate-900">
                  HMAC-SHA256 Webhook Inspector (0 SSRF)
                </h2>
                <p className="text-xs text-slate-500">
                  Локальный sink для демонстрации ретраев, Circuit Breaker и DLQ Replay без
                  исходящих запросов на произвольные URL
                </p>
              </div>
            </div>
            {inspector?.circuit_breaker && (
              <Badge
                tone={
                  (CB_STATE_META[inspector.circuit_breaker.state]?.tone ?? "amber")
                }
              >
                CB: {inspector.circuit_breaker.state.toUpperCase()} (
                {inspector.circuit_breaker.consecutive_failures})
              </Badge>
            )}
          </div>

          {/* Mode Toggle + Test Ping */}
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-slate-50/80 p-3">
            <div className="space-y-1">
              <div className="text-[11px] font-medium text-slate-600">
                Режим локального Webhook Sink:
              </div>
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
              className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
            >
              <IconWebhook size={13} />
              <span>{webhookBusy ? "Отправляю…" : "Отправить test-ping"}</span>
            </button>
          </div>

          {!session ? (
            <InlineAlert tone="indigo" title="Ленивый режим — песочница ещё не создана">
              Переключите режим симулятора (например, <code className="font-mono">fail_500</code>)
              или нажмите <strong>«Отправить test-ping»</strong> — создастся изолированная песочница
              с персональным Circuit Breaker и журналом HMAC-доставок.
            </InlineAlert>
          ) : inspector ? (
            <div className="space-y-3">
              {/* DLQ Jobs with 1-Click Replay */}
              <div className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-bold text-slate-800">
                    Dead-Letter Queue (DLQ · {inspector.dlq_jobs.length})
                  </span>
                </div>
                {inspector.dlq_jobs.length > 0 ? (
                  <div className="space-y-1.5">
                    {inspector.dlq_jobs.map((job) => (
                      <div
                        key={job.id}
                        className="flex flex-col gap-2 rounded-lg border border-rose-200 bg-rose-50/60 px-3 py-2 text-xs sm:flex-row sm:items-center sm:justify-between"
                      >
                        <div className="min-w-0 space-y-0.5">
                          <div className="flex flex-wrap items-center gap-1.5 font-mono text-[11px]">
                            <Badge tone="crimson">DLQ</Badge>
                            <span className="font-semibold text-slate-900">{job.job_type}</span>
                            <span className="text-slate-500">
                              попыток {job.attempts}/{job.max_attempts}
                            </span>
                          </div>
                          {job.last_error && (
                            <div className="truncate font-mono text-[10px] text-rose-800">
                              {job.last_error}
                            </div>
                          )}
                        </div>
                        <button
                          type="button"
                          disabled={replayingId === job.id}
                          onClick={() => void handleReplayDlq(job.id)}
                          className="shrink-0 rounded-lg bg-indigo-600 px-3 py-1.5 text-[11px] font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
                        >
                          {replayingId === job.id ? "Повторяю…" : "DLQ Replay"}
                        </button>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-slate-500">
                    Очередь DLQ пуста. Включите <code className="font-mono">fail_500</code> и
                    отправьте <code className="font-mono">test-ping</code>, чтобы увидеть backoff,
                    открытие CB и попадание в DLQ.
                  </p>
                )}
              </div>

              {/* Recent Signed Deliveries */}
              <div className="space-y-1.5">
                <div className="text-xs font-bold text-slate-800">
                  Журнал HMAC-доставок ({inspector.deliveries.length})
                </div>
                {inspector.deliveries.length > 0 ? (
                  <div className="max-h-[300px] overflow-y-auto divide-y divide-slate-100 rounded-xl border border-slate-200">
                    {inspector.deliveries.map((d) => {
                      const ok = d.status === "delivered";
                      return (
                        <div key={d.id} className="bg-white px-3 py-2 text-xs space-y-1">
                          <div className="flex flex-wrap items-center justify-between gap-1.5">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <Badge tone={ok ? "emerald" : "crimson"}>
                                {d.status}
                                {d.http_status != null ? ` (${d.http_status})` : ""}
                              </Badge>
                              <span className="font-mono text-[11px] font-semibold text-slate-900">
                                {d.event_type}
                              </span>
                              <span className="font-mono text-[10px] text-slate-500">
                                attempt #{d.attempt_number}
                              </span>
                            </div>
                            <span className="font-mono text-[10px] text-slate-400 tabular-nums">
                              {formatDateTimeRu(d.created_at)}
                            </span>
                          </div>
                          <div className="flex flex-wrap items-center justify-between gap-1 font-mono text-[10px] text-slate-500">
                            <span className="truncate">
                              X-AnomalyDesk-Signature: sha256={d.signature_hmac_sha256.slice(0, 20)}…
                            </span>
                            {d.response_excerpt && (
                              <span className="truncate max-w-[260px] text-slate-700">
                                {d.response_excerpt}
                              </span>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <p className="text-xs text-slate-500">
                    Пока нет доставок — нажмите «Отправить test-ping» или одобрите инцидент в
                    Telegram Preview.
                  </p>
                )}
              </div>
            </div>
          ) : null}
        </Card>
      </div>
    </div>
  );
}
