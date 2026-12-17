"use client";

import { useState } from "react";
import { categoryColor } from "@/lib/categories";
import { change, int, money, moneyBig } from "@/lib/format";
import { useSales } from "@/lib/hooks";
import type { SalesPeriod } from "@/lib/api/types";
import { RevenueBars } from "../charts";
import { useConsole } from "../providers";
import { BarRow, CardHead, Delta, Kpi, Kpis, LoadError, PageHead, Seg, Skeleton, Stale } from "../ui";

const PERIODS: { value: SalesPeriod; label: string }[] = [
  { value: "week", label: "Week" },
  { value: "month", label: "Month" },
  { value: "quarter", label: "Quarter" },
  { value: "year", label: "Year" },
];
const TABLE_LIMIT = 25;

export function SalesView() {
  const { storeId, store } = useConsole();
  const [period, setPeriod] = useState<SalesPeriod>("month");
  const [showAll, setShowAll] = useState(false);
  const { data: r, error, mutate } = useSales(storeId, period);

  const seg = <Seg label="Period" value={period} options={PERIODS} onChange={(p) => { setPeriod(p); setShowAll(false); }} />;

  if (error) return <LoadError error={error} retry={() => mutate()} />;
  if (!r) return <><PageHead title="Sales">{seg}</PageHead><Skeleton className="h-[480px]" /></>;

  const { current: c, previous: p } = r;
  const ch = change(c.revenue, p.revenue);
  const avg = c.bills ? c.revenue / c.bills : 0, avgP = p.bills ? p.revenue / p.bills : 0;
  const best = r.buckets.reduce((a, b) => (b.revenue > a.revenue ? b : a), r.buckets[0]);
  const catMax = r.categories[0]?.revenue ?? 1;
  const rows = showAll ? r.products : r.products.slice(0, TABLE_LIMIT);
  const by = { day: "Daily", week: "Weekly", month: "Monthly" }[r.bucketUnit] ?? "";

  return (
    <Stale on={r.period !== period || r.storeId !== storeId}>
      <PageHead
        title={`${r.name}: ${moneyBig(c.revenue)}${ch == null ? "" : `, ${ch >= 0 ? "up" : "down"} ${Math.abs(ch).toFixed(1)}% on ${r.previousLabel}`}`}
        sub={`${store ? `${store.name}, ${store.city}` : storeId} · ${r.label}`}
      >
        {seg}
      </PageHead>

      <Kpis>
        <Kpi hero label="Revenue" value={moneyBig(c.revenue)} detail={<><Delta a={c.revenue} b={p.revenue} onHero /> vs {r.previousLabel}</>} />
        <Kpi label="Bills" value={int(c.bills)} detail={<><Delta a={c.bills} b={p.bills} /> vs {r.previousLabel}</>} />
        <Kpi label="Average bill" value={money(avg)} detail={<><Delta a={avg} b={avgP} /> vs {r.previousLabel}</>} />
        <Kpi label="Units sold" value={int(c.units)} detail={`${int(r.products.length)} products sold`} />
        <Kpi label={`Best ${r.bucketUnit}`} value={best?.longLabel ?? "—"} detail={best ? money(best.revenue) : undefined} />
      </Kpis>

      <div className="card mt-4">
        <CardHead title={`${by} revenue`} sub={r.label} />
        <RevenueBars bars={r.buckets} />
      </div>

      <div className="mt-4 grid gap-4 md:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <div className="overflow-hidden rounded-[14px] border border-line bg-panel">
          <CardHead title="Products sold" sub={r.label} className="px-[18px] pt-4" />
          <div className="overflow-x-auto">
            <table className="tbl">
              <thead>
                <tr><th>#</th><th>Product</th><th>Category</th><th className="n">Units</th><th className="n">Revenue</th><th className="n">Share</th></tr>
              </thead>
              <tbody>
                {rows.map((x, i) => (
                  <tr key={x.productId}>
                    <td data-l="#">{i + 1}</td>
                    <td data-l="Product"><span><b>{x.name}</b><span className="block text-xs text-mute">{x.sku}</span></span></td>
                    <td data-l="Category">{x.category}</td>
                    <td data-l="Units" className="n">{int(x.units)}</td>
                    <td data-l="Revenue" className="n">{money(x.revenue)}</td>
                    <td data-l="Share" className="n">{c.revenue ? ((x.revenue / c.revenue) * 100).toFixed(1) : "0.0"}%</td>
                  </tr>
                ))}
                {!rows.length && <tr><td colSpan={6} data-l="" className="text-center text-mute">No sales in this period.</td></tr>}
              </tbody>
            </table>
          </div>
          {r.products.length > TABLE_LIMIT && (
            <div className="flex items-center justify-between gap-3 border-t border-line px-[18px] py-3 text-[13px] text-mute">
              <span>{showAll ? `All ${int(r.products.length)} products` : `Top ${TABLE_LIMIT} of ${int(r.products.length)} products by revenue`}</span>
              <button type="button" className="btn btn-sm" onClick={() => setShowAll((s) => !s)}>{showAll ? "Show top 25" : "Show all"}</button>
            </div>
          )}
        </div>

        <div className="card">
          <CardHead title="Revenue by category" sub={r.label} />
          <div className="flex flex-col gap-2.5">
            {r.categories.map((x) => (
              <BarRow key={x.category} rank="●" color={categoryColor(x.category)} name={x.category} pct={(x.revenue / catMax) * 100} value={moneyBig(x.revenue)} sub={`${c.revenue ? ((x.revenue / c.revenue) * 100).toFixed(1) : 0}%`} />
            ))}
          </div>
        </div>
      </div>
    </Stale>
  );
}
