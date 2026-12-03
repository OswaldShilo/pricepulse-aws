"use client";

import { useId } from "react";
import { categoryColor } from "@/lib/categories";
import { hourLabel, money, moneyAxis } from "@/lib/format";
import { useSize } from "@/lib/hooks";
import type { CategoryRevenue } from "@/lib/api/types";

/** A "nice" axis: ~4 gridlines on round steps. */
function niceScale(max: number) {
  if (max <= 0) return { step: 1, top: 4 };
  const raw = max / 4, p = Math.pow(10, Math.floor(Math.log10(raw))), n = raw / p;
  const step = (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * p;
  return { step, top: Math.ceil(max / step) * step };
}

function Grid({ top, step, y, l, r }: { top: number; step: number; y: (v: number) => number; l: number; r: number }) {
  const lines = [];
  for (let v = 0; v <= top + 1e-6; v += step)
    lines.push(
      <g key={v}>
        <line x1={l} x2={r} y1={y(v)} y2={y(v)} stroke="var(--color-line)" />
        <text x={l - 8} y={y(v) + 4} textAnchor="end">{moneyAxis(v)}</text>
      </g>,
    );
  return <>{lines}</>;
}

/** Cumulative sales through the day vs the same weekday last week (dashed). */
export function DayLineChart({ today, compare, todayLabel, compareLabel }: { today: number[]; compare: number[]; todayLabel: string; compareLabel: string }) {
  const [ref, { w: W, h: H }] = useSize<HTMLDivElement>();
  const gid = useId().replace(/:/g, "");
  const N = 24;
  let body = null;
  if (W > 0) {
    const m = { l: 52, r: W < 520 ? 64 : 78, t: 18, b: 28 }, pw = W - m.l - m.r, ph = H - m.t - m.b;
    const { step, top } = niceScale(Math.max(...today, ...compare, 1));
    const x = (i: number) => m.l + (i * pw) / (N - 1), y = (v: number) => m.t + ph - (v / top) * ph;
    const path = (a: number[]) => a.map((v, i) => `${i ? "L" : "M"}${x(i)},${y(v)}`).join("");
    const n = today.length - 1, ev = W < 520 ? 6 : 3;
    body = (
      <svg className="absolute inset-0 size-full">
        <Grid top={top} step={step} y={y} l={m.l} r={W - m.r} />
        {Array.from({ length: N }, (_, i) => i).filter((i) => i % ev === 0).map((i) => (
          <text key={i} x={x(i)} y={H - 8} textAnchor="middle">{hourLabel(i)}</text>
        ))}
        <defs>
          <linearGradient id={gid} x1="0" x2="0" y1="0" y2="1">
            <stop offset="0" stopColor="var(--color-mark)" stopOpacity=".35" />
            <stop offset="1" stopColor="var(--color-mark)" stopOpacity="0" />
          </linearGradient>
        </defs>
        <path d={path(compare)} fill="none" stroke="var(--color-mute)" strokeWidth={1.5} strokeDasharray="4 4" />
        {n >= 0 && (
          <>
            <path d={`${path(today)}L${x(n)},${y(0)}L${x(0)},${y(0)}Z`} fill={`url(#${gid})`} />
            <path d={path(today)} fill="none" stroke="var(--color-mark)" strokeWidth={3} strokeLinejoin="round" />
            <circle cx={x(n)} cy={y(today[n])} r={5} fill="var(--color-mark)" stroke="var(--color-panel)" strokeWidth={2} />
            <text className="lbl" x={Math.min(x(n), W - m.r - 30)} y={y(today[n]) - 12} textAnchor="middle">
              {todayLabel} {moneyAxis(today[n])}
            </text>
          </>
        )}
        <text x={x(N - 1) + 6} y={y(compare[N - 1] ?? 0) + 4}>{compareLabel}</text>
      </svg>
    );
  }
  return (
    <div ref={ref} className="relative min-h-[300px]" role="img" aria-label={`Cumulative sales by hour, ${todayLabel} compared with ${compareLabel}`}>
      {body}
    </div>
  );
}

/** Revenue bars per bucket with the peak highlighted and labelled. */
export function RevenueBars({ bars }: { bars: { label: string; longLabel?: string; revenue: number }[] }) {
  const [ref, { w: W, h: H }] = useSize<HTMLDivElement>();
  let body = null;
  if (W > 0 && bars.length) {
    const m = { l: 54, r: 10, t: 26, b: 28 }, pw = W - m.l - m.r, ph = H - m.t - m.b, n = bars.length;
    const { step, top } = niceScale(Math.max(...bars.map((b) => b.revenue), 1));
    const bw = pw / n, gap = Math.min(10, bw * 0.28), y = (v: number) => m.t + ph - (v / top) * ph;
    const mi = bars.reduce((a, b, i) => (b.revenue > bars[a].revenue ? i : a), 0);
    const every = Math.max(1, Math.ceil((n * 46) / pw));
    const px = m.l + mi * bw + bw / 2;
    body = (
      <svg className="absolute inset-0 size-full">
        <Grid top={top} step={step} y={y} l={m.l} r={W - m.r} />
        {bars.map((b, i) => {
          const bx = m.l + i * bw + gap / 2;
          return (
            <g key={i}>
              <rect x={bx} y={y(b.revenue)} width={Math.max(1, bw - gap)} height={y(0) - y(b.revenue)} rx={3} fill="var(--color-mark)" fillOpacity={i === mi ? 1 : 0.5}>
                <title>{`${b.longLabel ?? b.label}: ${money(b.revenue)}`}</title>
              </rect>
              {(i % every === 0 || (i === n - 1 && n <= 13)) && (
                <text x={bx + (bw - gap) / 2} y={H - 8} textAnchor="middle">{b.label}</text>
              )}
            </g>
          );
        })}
        {bars[mi].revenue > 0 && (
          <text className="lbl" x={Math.min(Math.max(px, m.l + 40), W - 50)} y={y(bars[mi].revenue) - 8} textAnchor="middle">
            Peak {moneyAxis(bars[mi].revenue)}
          </text>
        )}
      </svg>
    );
  }
  return (
    <div ref={ref} className="relative min-h-[300px]" role="img" aria-label="Revenue over the selected period">
      {body}
    </div>
  );
}

export function CategoryDonut({ parts }: { parts: CategoryRevenue[] }) {
  const total = parts.reduce((a, p) => a + p.revenue, 0);
  const r = 58, C = 2 * Math.PI * r;
  let off = 0;
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] items-center gap-4 sm:grid-cols-[150px_minmax(0,1fr)]">
      <svg viewBox="0 0 160 160" width={150} height={150} className="mx-auto max-w-[170px] sm:mx-0" role="img" aria-label="Share of item sales by category">
        {total > 0 ? (
          parts.map((p) => {
            const len = (p.revenue / total) * C;
            const el = (
              <circle key={p.category} r={r} cx={80} cy={80} fill="none" stroke={categoryColor(p.category)} strokeWidth={24}
                strokeDasharray={`${Math.max(0, len - 1.5)} ${C}`} strokeDashoffset={-off} transform="rotate(-90 80 80)" />
            );
            off += len;
            return el;
          })
        ) : (
          <circle r={r} cx={80} cy={80} fill="none" stroke="var(--color-line)" strokeWidth={24} />
        )}
        <text x={80} y={76} textAnchor="middle" style={{ fontSize: 11 }}>Item sales</text>
        <text x={80} y={95} textAnchor="middle" style={{ fontSize: 15, fontWeight: 800, fill: "var(--color-ink)" }}>{moneyAxis(total)}</text>
      </svg>
      <div className="flex flex-col gap-[7px] text-sm">
        {parts.map((p) => (
          <div key={p.category} className="grid grid-cols-[12px_minmax(0,1fr)_auto_auto] items-center gap-2">
            <i className="size-2.5 rounded-[3px]" style={{ background: categoryColor(p.category) }} />
            <span className="truncate">{p.category}</span>
            <b className="num whitespace-nowrap">{money(p.revenue)}</b>
            <em className="w-[3em] text-right text-[13px] not-italic text-mute">{((p.revenue / total) * 100).toFixed(0)}%</em>
          </div>
        ))}
        {!parts.length && <span className="text-mute">No sales yet.</span>}
      </div>
    </div>
  );
}
