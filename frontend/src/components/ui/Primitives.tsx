import type { ReactNode } from "react";

export type Tone = "slate" | "indigo" | "emerald" | "amber" | "crimson";

const BADGE_CLASS: Record<Tone, string> = {
  slate: "ml-badge-neutral",
  indigo: "ml-badge-accent",
  emerald: "ml-badge-gain",
  amber: "ml-badge-warn",
  crimson: "ml-badge-loss",
};

const ALERT_CLASS: Record<Tone, string> = {
  slate: "ml-alert-neutral",
  indigo: "ml-alert-accent",
  emerald: "ml-alert-gain",
  amber: "ml-alert-warn",
  crimson: "ml-alert-loss",
};

export function Badge({
  children,
  tone = "slate",
  className = "",
  title,
}: {
  children: ReactNode;
  tone?: Tone;
  className?: string;
  title?: string;
}) {
  return (
    <span title={title} className={`ml-badge ${BADGE_CLASS[tone]} ${className}`}>
      {children}
    </span>
  );
}

export function Card({
  children,
  className = "",
}: {
  children: ReactNode;
  className?: string;
}) {
  return <section className={`ml-sheet ${className}`}>{children}</section>;
}

export function SegmentedControl<T extends string>({
  options,
  value,
  onChange,
  ariaLabel,
  size = "sm",
}: {
  options: readonly { value: T; label: string }[];
  value: T;
  onChange: (next: T) => void;
  ariaLabel: string;
  size?: "xs" | "sm";
}) {
  const pad = size === "xs" ? "!px-2 !py-1 !text-[11px]" : "";
  return (
    <div role="group" aria-label={ariaLabel} className="ml-seg">
      {options.map((opt) => (
        <button
          key={opt.value}
          type="button"
          aria-pressed={opt.value === value}
          onClick={() => onChange(opt.value)}
          className={`ml-seg-btn ${pad}`}
        >
          {opt.label}
        </button>
      ))}
    </div>
  );
}

export function SkeletonBlock({ className = "h-4 w-full" }: { className?: string }) {
  return <div className={`ml-skeleton ${className}`} aria-hidden="true" />;
}

export function InlineAlert({
  tone = "amber",
  title,
  children,
}: {
  tone?: Tone;
  title?: string;
  children: ReactNode;
}) {
  return (
    <div role="status" className={`ml-alert ${ALERT_CLASS[tone]}`}>
      {title && <div className="font-semibold mb-0.5">{title}</div>}
      <div>{children}</div>
    </div>
  );
}
