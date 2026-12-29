import { useState } from "react";
import type { FactEntry, RenderedFactChip, RenderedSegment } from "../../api/types";
import { IconX } from "../ui/Icons";

interface InspectedFact {
  id: string;
  metric: string;
  formatted_ru: string;
  raw_value: string;
  unit: string;
  formula: string;
  sql_filter: string;
  row_count: number;
}

function fromChip(chip: RenderedFactChip): InspectedFact {
  return {
    id: chip.fact_id,
    metric: chip.metric,
    formatted_ru: chip.formatted_ru,
    raw_value: chip.raw_value,
    unit: chip.unit,
    formula: chip.formula,
    sql_filter: chip.sql_filter,
    row_count: chip.row_count,
  };
}

/**
 * Renders verified Grounded AI segments with clickable {{F_id}} lineage chips
 * and {{Q_id}} quote chips (strict React text nodes, zero raw HTML injection).
 */
export function FactSegments({
  segments,
  onSelectQuote,
  className = "text-[13px] leading-6 text-slate-800",
}: {
  segments: readonly RenderedSegment[];
  onSelectQuote?: (quoteId: string) => void;
  className?: string;
}) {
  const [selectedFact, setSelectedFact] = useState<InspectedFact | null>(null);

  return (
    <div>
      <p className={className}>
        {segments.map((seg, idx) => {
          if (seg.type === "text") {
            return <span key={idx}>{seg.text}</span>;
          }
          if (seg.type === "fact_chip") {
            const isOpen = selectedFact?.id === seg.fact_id;
            return (
              <button
                key={`${seg.fact_id}-${idx}`}
                type="button"
                data-fact-id={seg.fact_id}
                aria-expanded={isOpen}
                onClick={() =>
                  setSelectedFact((prev) =>
                    prev?.id === seg.fact_id ? null : fromChip(seg),
                  )
                }
                className={`mx-0.5 inline-flex items-baseline gap-1 rounded-md border px-1.5 py-0.5 text-[12px] font-semibold tabular-nums transition-colors align-baseline ${
                  isOpen
                    ? "border-indigo-500 bg-indigo-600 text-white shadow-sm"
                    : "border-indigo-200 bg-indigo-50 text-indigo-900 hover:border-indigo-300 hover:bg-indigo-100"
                }`}
                title={`FactLedger ${seg.fact_id}: нажмите, чтобы проверить формулу и SQL-фильтр`}
              >
                <span>{seg.formatted_ru}</span>
                <span
                  className={`font-mono text-[10px] font-semibold ${
                    isOpen ? "text-indigo-100" : "text-indigo-600"
                  }`}
                >
                  {seg.fact_id}
                </span>
              </button>
            );
          }
          // quote_chip
          return (
            <button
              key={`${seg.quote_id}-${idx}`}
              type="button"
              data-quote-id={seg.quote_id}
              onClick={() => onSelectQuote?.(seg.quote_id)}
              className="mx-0.5 inline-flex items-baseline gap-1 rounded-md border border-amber-200 bg-amber-50 px-1.5 py-0.5 text-[11px] font-medium text-amber-950 hover:bg-amber-100 align-baseline"
              title={`Цитата ${seg.quote_id} (${seg.external_ref}) — показать источник`}
            >
              <span className="font-mono text-[10px] font-semibold text-amber-800">
                {seg.quote_id}
              </span>
              <span className="max-w-[180px] truncate">«{seg.exact_text_ru}»</span>
            </button>
          );
        })}
      </p>

      {selectedFact && (
        <FactLineagePopover fact={selectedFact} onClose={() => setSelectedFact(null)} />
      )}
    </div>
  );
}

export function FactLineagePopover({
  fact,
  onClose,
}: {
  fact: InspectedFact | FactEntry;
  onClose: () => void;
}) {
  return (
    <div
      role="dialog"
      aria-label={`Детали факта ${fact.id}`}
      className="mt-2 rounded-lg border border-indigo-200 bg-indigo-50/60 p-3 text-xs text-slate-800 shadow-sm"
    >
      <div className="mb-2 flex items-start justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="rounded bg-indigo-600 px-1.5 py-0.5 font-mono text-[11px] font-bold text-white">
            {`{{${fact.id}}}`}
          </span>
          <span className="font-mono text-[11px] font-semibold text-indigo-950">
            {fact.metric}
          </span>
          <span className="rounded bg-white px-1.5 py-0.5 font-mono text-[11px] font-semibold text-slate-900 border border-indigo-100 tabular-nums">
            {fact.formatted_ru}
          </span>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Закрыть детали факта"
          className="rounded p-0.5 text-slate-500 hover:bg-indigo-100 hover:text-slate-900"
        >
          <IconX size={14} />
        </button>
      </div>

      <dl className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
        <div className="rounded border border-indigo-100 bg-white px-2.5 py-1.5">
          <dt className="text-[10px] font-medium uppercase tracking-wide text-slate-500">
            Точное значение (Decimal)
          </dt>
          <dd className="mt-0.5 font-mono text-[11px] font-semibold text-slate-900 tabular-nums">
            {fact.raw_value} <span className="text-slate-400">({fact.unit})</span>
          </dd>
        </div>
        <div className="rounded border border-indigo-100 bg-white px-2.5 py-1.5">
          <dt className="text-[10px] font-medium uppercase tracking-wide text-slate-500">
            Агрегировано строк (row_count)
          </dt>
          <dd className="mt-0.5 font-mono text-[11px] font-semibold text-slate-900 tabular-nums">
            {fact.row_count}
          </dd>
        </div>
        <div className="rounded border border-indigo-100 bg-white px-2.5 py-1.5 sm:col-span-2">
          <dt className="text-[10px] font-medium uppercase tracking-wide text-slate-500">
            Формула
          </dt>
          <dd className="mt-0.5 text-[11px] text-slate-800">{fact.formula}</dd>
        </div>
        <div className="rounded border border-indigo-100 bg-white px-2.5 py-1.5 sm:col-span-2">
          <dt className="text-[10px] font-medium uppercase tracking-wide text-slate-500">
            SQL-фильтр
          </dt>
          <dd className="mt-0.5 break-all font-mono text-[11px] text-slate-700">
            {fact.sql_filter}
          </dd>
        </div>
      </dl>
    </div>
  );
}
