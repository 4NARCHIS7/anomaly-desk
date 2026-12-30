import type { components } from "./schema";

export type Schema = components["schemas"];

export type ChannelCode = Schema["ChannelCode"];
export type AnomalySeverity = Schema["AnomalySeverity"];
export type AnomalyStatus = Schema["AnomalyStatus"];
export type ProposedAction = Schema["ProposedAction"];
export type ActorChannel = Schema["ActorChannel"];
export type WebhookInspectorMode = Schema["WebhookInspectorMode"];

export type HealthResponse = Schema["HealthResponse"];
export type ReadinessResponse = Schema["ReadinessResponse"];

export type OverviewResponse = Schema["OverviewResponse"];
export type OverviewPnlRow = Schema["OverviewPnlRow"];
export type OverviewPnlSummary = Schema["OverviewPnlSummary"];
export type OverviewCostBreakdown = Schema["OverviewCostBreakdown"];
export type OverviewTimeseriesPoint = Schema["OverviewTimeseriesPoint"];
export type OverviewAnomalyMarker = Schema["OverviewAnomalyMarker"];
export type OverviewBleederItem = Schema["OverviewBleederItem"];

export type AnomalyListItem = Schema["AnomalyListItem"];
export type AnomalyListResponse = Schema["AnomalyListResponse"];
export type AnomalyDetailResponse = Schema["AnomalyDetailResponse"];
export type AuditLogItem = Schema["AuditLogItemSchema"];
export type FactEntry = Schema["FactEntrySchema"];
export type FactLedger = Schema["FactLedgerSchema"];
export type WaterfallPayload = Schema["WaterfallPayloadSchema"];
export type WaterfallComponent = Schema["WaterfallComponentSchema"];
export type ShapleyPayload = Schema["ShapleyPayloadSchema"];
export type OpsEventEvidence = Schema["OpsEventEvidenceSchema"];
export type QuoteCandidate = Schema["QuoteCandidateSchema"];

export type RenderedTextSegment = Schema["RenderedTextSegmentSchema"];
export type RenderedFactChip = Schema["RenderedFactChipSchema"];
export type RenderedQuoteChip = Schema["RenderedQuoteChipSchema"];
export type RenderedSegment = RenderedTextSegment | RenderedFactChip | RenderedQuoteChip;
export type RootCauseRendered = Schema["RootCauseRenderedSchema"];
export type ExplainAnomalyRequest = Schema["ExplainAnomalyRequest"];
export type ExplainAnomalyResponse = Schema["ExplainAnomalyResponse"];
export type VerifierSummary = Schema["VerifierSummarySchema"];
export type VerifierViolation = Schema["VerifierViolationSchema"];

export type HitlActionRequest = Schema["HitlActionRequest"];
export type HitlActionResponse = Schema["HitlActionResponse"];

export type CreateSandboxResponse = Schema["CreateSandboxResponse"];
export type SimulateSandboxRequest = Schema["SimulateSandboxRequest"];
export type SimulateSandboxResponse = Schema["SimulateSandboxResponse"];
export type IngestBatchResponse = Schema["IngestBatchResponse"];
export type IngestViolation = Schema["IngestViolationSchema"];
export type SandboxBatchesResponse = Schema["SandboxBatchesResponse"];

export type TelegramStatusResponse = Schema["TelegramStatusResponse"];
export type TelegramPreviewResponse = Schema["TelegramPreviewResponse"];
export type TelegramInlineButton = Schema["TelegramInlineButtonSchema"];
export type TelegramLinkResponse = Schema["TelegramLinkResponse"];

export type EvalReportResponse = Schema["EvalReportResponse"];
export type EvalGate = Schema["EvalGateSchema"];
export type EvalMetrics = Schema["EvalMetricsSchema"];
export type EvalCategorySummary = Schema["EvalCategorySummarySchema"];
export type EvalCaseTrace = Schema["EvalCaseTraceSchema"];
export type TestVerifierRequest = Schema["TestVerifierRequest"];
export type TestVerifierResponse = Schema["TestVerifierResponse"];

export type RuntimeStatusResponse = Schema["RuntimeStatusResponse"];
export type CircuitBreakerStatus = Schema["CircuitBreakerStatusSchema"];
export type WebhookDeliveryItem = Schema["WebhookDeliveryItemSchema"];
export type OutboxJobSummary = Schema["OutboxJobSummarySchema"];
export type WebhookInspectorResponse = Schema["WebhookInspectorResponse"];
export type WebhookTestPingResponse = Schema["WebhookTestPingResponse"];
export type DlqReplayResponse = Schema["DlqReplayResponse"];

export type ExportFormat = "csv" | "xlsx" | "md";
export type SampleCsvPreset =
  | "normal_wb"
  | "promo_11_11_soft"
  | "broken_below_cogs_hard"
  | "cp1251_semicolon";
export type TestVerifierPreset =
  | "valid_grounded"
  | "raw_number_mutation"
  | "fake_quote_hallucination"
  | "prompt_injection_url"
  | "invalid_action_enum";
