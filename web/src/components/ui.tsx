"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { change } from "@/lib/format";
import type { StockStatus } from "@/lib/api/types";

export function PageHead({ title, sub, children }: { title: ReactNode; sub?: ReactNode; children?: ReactNode }) {
  return (
    <div className="mb-[18px] flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1>{title}</h1>
        {sub && <p className="mt-1.5 text-mute">{sub}</p>}
      </div>
      {children}
    </div>
  );
}

export function CardHead({ title, sub, children, className = "" }: { title: ReactNode; sub?: ReactNode; children?: ReactNode; className?: string }) {
  return (
    <div className={`mb-3 flex flex-wrap items-baseline justify-between gap-2.5 ${className}`}>
      <h2>{title}</h2>
      {sub && <span className="text-[13px] text-mute">{sub}</span>}
      {children}
    </div>
  );
}

export function Kpis({ children }: { children: ReactNode }) {
  return <div className="grid grid-cols-[repeat(auto-fit,minmax(150px,1fr))] gap-3 [&>[data-hero]]:max-sm:col-span-full">{children}</div>;
}

/** A KPI tile. With `href` it links somewhere; with `onClick` it acts as a toggle (`active` shows it's on). */
export function Kpi({ label, value, detail, hero, href, onClick, active }: {
  label: string;
  value: ReactNode;
  detail?: ReactNode;
  hero?: boolean;
  href?: string;
  onClick?: () => void;
  active?: boolean;
}) {
  const filled = hero || active;
  const cls = `block rounded-[14px] border px-4 py-3.5 text-left ${filled ? "border-tag bg-tag text-ink" : "border-line bg-panel"} ${href || onClick ? "transition-colors hover:border-mark" : ""}`;
  const body = (
    <>
      <div className={`flex items-center justify-between gap-2 text-[13px] font-semibold ${filled ? "" : "text-mute"}`}>
        {label}
        {(href || onClick) && <span aria-hidden className="text-[15px] leading-none opacity-60">{onClick && active ? "×" : "›"}</span>}
      </div>
      <div className="mt-0.5 truncate text-[clamp(22px,2.2vw,28px)] font-extrabold tracking-[-0.02em]">{value}</div>
      {detail != null && <div className={`mt-0.5 truncate text-[13px] ${filled ? "" : "text-mute"}`}>{detail}</div>}
    </>
  );
  if (href) return <Link href={href} className={cls} data-hero={hero || undefined}>{body}</Link>;
  if (onClick) return <button type="button" aria-pressed={!!active} onClick={onClick} className={cls} data-hero={hero || undefined}>{body}</button>;
  return <div className={cls} data-hero={hero || undefined}>{body}</div>;
}

/** ▲ 4.2% / ▼ 1.0%. Green/red except on the yellow hero tile, where it stays charcoal. */
export function Delta({ a, b, onHero }: { a: number; b: number; onHero?: boolean }) {
  const c = change(a, b);
  if (c == null) return <span className="font-bold">new</span>;
  const up = c >= 0;
  return (
    <span className={`font-bold ${onHero ? "" : up ? "text-ok" : "text-red"}`}>
      {up ? "▲" : "▼"} {Math.abs(c).toFixed(1)}%
    </span>
  );
}

export function Seg<T extends string>({ value, options, onChange, className = "", label }: {
  value: T;
  options: { value: T; label: string }[];
  onChange: (v: T) => void;
  className?: string;
  label?: string;
}) {
  return (
    <div role="radiogroup" aria-label={label} className={`inline-flex max-w-full shrink-0 flex-wrap gap-0.5 rounded-xl border border-line bg-sub p-1 ${className}`}>
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          role="radio"
          aria-checked={o.value === value}
          onClick={() => onChange(o.value)}
          className={`min-h-10 flex-auto whitespace-nowrap rounded-[9px] px-4 py-2 font-bold ${o.value === value ? "bg-panel text-ink shadow-[0_1px_3px_rgba(0,0,0,.12)]" : "text-mute"}`}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

const STATUS = {
  ok: { cls: "bg-okbg text-ok", label: "In stock", color: "var(--color-ok)" },
  low: { cls: "bg-amberbg text-amber", label: "Low", color: "var(--color-amber)" },
  out: { cls: "bg-redbg text-red", label: "Out of stock", color: "var(--color-red)" },
} as const;

export const statusColor = (s: StockStatus) => STATUS[s].color;

export function StatusTag({ status }: { status: StockStatus }) {
  return <span className={`tag ${STATUS[status].cls}`}>{STATUS[status].label}</span>;
}

export function Empty({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <div className={`px-[18px] py-9 text-center text-mute ${className}`}>{children}</div>;
}

export function LoadError({ error, retry }: { error: unknown; retry?: () => void }) {
  return (
    <div className="card border-red/40 bg-redbg text-red" role="alert">
      <b>Couldn&apos;t load this data.</b> <span>{error instanceof Error ? error.message : String(error)}</span>
      {retry && (
        <button type="button" className="btn btn-sm ml-3" onClick={retry}>
          Retry
        </button>
      )}
    </div>
  );
}

/**
 * Wraps a page whose data is for a different store or period than the one selected (SWR keeps the
 * previous response on screen while the new one loads; an uncached live request can take ~8 s).
 */
export function Stale({ on, children }: { on: boolean; children: ReactNode }) {
  return (
    <>
      {on && (
        <div role="status" className="fixed bottom-4 right-4 z-50 animate-pulse rounded-full border border-line bg-panel px-3 py-1.5 text-[13px] font-semibold shadow">
          Loading…
        </div>
      )}
      <div aria-busy={on} className={on ? "opacity-60 transition-opacity" : "transition-opacity"}>{children}</div>
    </>
  );
}

export function Skeleton({ className = "" }: { className?: string }) {
  return <div className={`animate-pulse rounded-[14px] border border-line bg-panel/70 ${className}`} />;
}

/** Ranked row with a progress bar, used by "Most sold" and "Revenue by category". */
export function BarRow({ rank, name, pct, value, sub, color }: { rank: ReactNode; name: string; pct: number; value: ReactNode; sub?: ReactNode; color?: string }) {
  return (
    <div className="grid grid-cols-[22px_minmax(0,1fr)_auto] items-center gap-2.5">
      <span className="text-[13px] font-extrabold text-mute" style={color ? { color } : undefined}>{rank}</span>
      <div>
        <div className="truncate font-semibold" title={name}>{name}</div>
        <div className="mt-[5px] h-1.5 overflow-hidden rounded-[3px] bg-sub">
          <i className="block h-full rounded-[3px]" style={{ width: `${Math.max(0, Math.min(100, pct))}%`, background: color ?? "var(--color-mark)" }} />
        </div>
      </div>
      <div className="num text-right font-bold whitespace-nowrap">
        {value}
        {sub != null && <small className="block font-medium text-mute">{sub}</small>}
      </div>
    </div>
  );
}
