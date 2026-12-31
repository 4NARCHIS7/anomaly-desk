import { useEffect, useRef, useState } from "react";
import type { FactEntry, RenderedFactChip, RenderedSegment } from "../../api/types";
import { isNegativeDecimal } from "../../lib/format";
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
 * Renders verified Grounded AI segments with calm Mineral Ledger {{F_id}} underline chips
 * and full untruncated {{Q_id}} quotes (strict React text nodes, zero raw HTML injection).
 */
export function FactSegments({
  segments,
  onSelectQuote,
  className = "text-[13px] leading-6 text-[#141413]",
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
            const neg = isNegativeDecimal(seg.raw_value);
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
                className="ml-fact-chip align-baseline"
                title={`FactLedger ${seg.fact_id}: формула и SQL-фильтр`}
              >
                <span className={!isOpen && neg ? "text-[#B42318]" : ""}>
                  {seg.formatted_ru}
                </span>
                <span
                  className={`font-mono text-[10px] font-medium ${
                    isOpen ? "text-white/80" : "text-[#0D4F55]"
                  }`}
                >
                  {seg.fact_id}
                </span>
              </button>
            );
          }
          // Full untruncated inline quote chip (span role="button" keeps punctuation flowing!)
          return (
            <span
              key={`${seg.quote_id}-${idx}`}
              role="button"
              tabIndex={0}
              data-quote-id={seg.quote_id}
              onClick={() => onSelectQuote?.(seg.quote_id)}
              onKeyDown={(ev) => {
                if (ev.key === "Enter" || ev.key === " ") {
                  ev.preventDefault();
                  onSelectQuote?.(seg.quote_id);
                }
              }}
              className="mx-0.5 inline border-b border-dashed border-[#9A5B13] bg-[#F6EFE2]/70 px-1 text-[12px] text-[#141413] hover:bg-[#F6EFE2] cursor-pointer [box-decoration-break:clone]"
              title={`Цитата ${seg.quote_id} (${seg.external_ref})`}
            >
              <span className="mr-1 font-mono text-[10px] font-semibold text-[#9A5B13]">
                {seg.quote_id}
              </span>
              <span>«{seg.exact_text_ru}»</span>
            </span>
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
  const popRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    // Ensure popover stays fully visible inside scrollable drawers on 360px viewports
    popRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [fact.id]);

  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") {
        // stopImmediatePropagation prevents IncidentDrawer's window keydown listener
        // from also firing on the same Escape press (1st Esc: popover, 2nd Esc: drawer).
        ev.preventDefault();
        ev.stopPropagation();
        ev.stopImmediatePropagation();
        onClose();
      }
    };
    const onPointerDown = (ev: MouseEvent | TouchEvent) => {
      const target = ev.target;
      if (
        popRef.current &&
        target instanceof Node &&
        !popRef.current.contains(target) &&
        !(target instanceof Element && target.closest(`[data-fact-id="${fact.id}"]`))
      ) {
        onClose();
      }
    };
    window.addEventListener("keydown", onKey, true);
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("touchstart", onPointerDown);
    return () => {
      window.removeEventListener("keydown", onKey, true);
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("touchstart", onPointerDown);
    };
  }, [onClose, fact.id]);

  const neg = isNegativeDecimal(fact.raw_value);

  return (
    <div
      ref={popRef}
      role="dialog"
      aria-label={`Детали факта ${fact.id}`}
      className="mt-2 max-h-[70vh] overflow-y-auto border border-[#C9C6BC] border-l-2 border-l-[#0D4F55] bg-[#F8F7F3] p-3 text-xs text-[#141413]"
    >
      <div className="mb-2 flex items-start justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <span className="bg-[#0D4F55] px-1.5 py-0.5 font-mono text-[11px] font-semibold text-white">
            {`{{${fact.id}}}`}
          </span>
          <span className="font-mono text-[11px] font-semibold text-[#141413]">
            {fact.metric}
          </span>
          <span
            className={`font-semibold tabular-nums ${
              neg ? "text-[#B42318]" : "text-[#141413]"
            }`}
          >
            {fact.formatted_ru}
          </span>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Закрыть детали факта"
          className="ml-touch -mr-2 -my-2 md:m-0 md:p-1 text-[#52504A] hover:bg-[#ECEAE3] hover:text-[#141413] cursor-pointer"
        >
          <IconX size={15} />
        </button>
      </div>

      <dl className="ml-hairline-grid grid-cols-1 sm:grid-cols-2">
        <div className="bg-white px-2.5 py-1.5">
          <dt className="ml-kicker">Decimal</dt>
          <dd className="mt-0.5 font-mono text-[11px] font-semibold text-[#141413] tabular-nums">
            {fact.raw_value} <span className="font-normal text-[#78756D]">({fact.unit})</span>
          </dd>
        </div>
        <div className="bg-white px-2.5 py-1.5">
          <dt className="ml-kicker">Строк (row_count)</dt>
          <dd className="mt-0.5 font-mono text-[11px] font-semibold text-[#141413] tabular-nums">
            {fact.row_count}
          </dd>
        </div>
        <div className="bg-white px-2.5 py-1.5 sm:col-span-2">
          <dt className="ml-kicker">Формула</dt>
          <dd className="mt-0.5 text-[11px] text-[#141413]">{fact.formula}</dd>
        </div>
        <div className="bg-white px-2.5 py-1.5 sm:col-span-2 min-w-0">
          <dt className="ml-kicker mb-0.5">SQL-фильтр</dt>
          <dd className="overflow-x-auto whitespace-pre bg-[#141413] px-2.5 py-1.5 font-mono text-[11px] leading-5 text-[#F4F3EF]">
            {fact.sql_filter}
          </dd>
        </div>
      </dl>
    </div>
  );
}
