"use client";

import { useSearchParams } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { int, money, money2 } from "@/lib/format";
import { useInventory } from "@/lib/hooks";
import type { StockItem } from "@/lib/api/types";
import { useConsole } from "../providers";
import { Empty, Kpi, Kpis, LoadError, PageHead, Seg, Skeleton, Stale, StatusTag, statusColor } from "../ui";

type StatusFilter = "all" | "low" | "out";
type SortKey = "name" | "category" | "supplier" | "onHand" | "reorderPoint" | "cost" | "price" | "competitorPrice" | "margin" | "status";

const PAGE = 50;
const STATUS_RANK = { out: 0, low: 1, ok: 2 };

const margin = (p: StockItem) => (p.cost == null ? null : ((p.price - p.cost) / p.price) * 100);
const parseStatus = (s: string | null): StatusFilter => (s === "low" || s === "out" ? s : "all");

const COLS: { key: SortKey; label: string; num?: boolean }[] = [
  { key: "name", label: "Product" },
  { key: "category", label: "Category" },
  { key: "supplier", label: "Supplier" },
  { key: "onHand", label: "In stock" },
  { key: "reorderPoint", label: "Reorder at", num: true },
  { key: "cost", label: "Cost", num: true },
  { key: "price", label: "Price", num: true },
  { key: "competitorPrice", label: "Competitor", num: true },
  { key: "margin", label: "Margin", num: true },
  { key: "status", label: "Status" },
];

function sortValue(p: StockItem, k: SortKey): string | number | null {
  if (k === "margin") return margin(p);
  if (k === "status") return STATUS_RANK[p.status];
  return p[k];
}

export function InventoryView() {
  const { storeId, store } = useConsole();
  const { data: inv, error, mutate } = useInventory(storeId);
  const params = useSearchParams();
  const paramStatus = parseStatus(params.get("status"));
  const paramQ = params.get("q") ?? "";

  const [q, setQ] = useState(paramQ);
  const [cat, setCat] = useState("All");
  const [status, setStatus] = useState<StatusFilter>(paramStatus);
  const [sort, setSort] = useState<{ key: SortKey; dir: 1 | -1 }>({ key: "status", dir: 1 });
  const [limit, setLimit] = useState(PAGE);

  // "View all" on the overview links here with ?status=low
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- follow the URL when it changes
    setStatus(paramStatus);
  }, [paramStatus]);
  // Low-stock rows on the overview link here with ?q=<sku>
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- follow the URL when it changes
    setQ(paramQ);
  }, [paramQ]);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- back to page one when the result set changes
    setLimit(PAGE);
  }, [q, cat, status, sort, storeId]);

  const items = useMemo(() => inv?.items ?? [], [inv]);
  const cats = useMemo(() => [...new Set(items.map((i) => i.category))].sort(), [items]);

  const rows = useMemo(() => {
    const s = q.trim().toLowerCase();
    const out = items.filter(
      (p) =>
        (cat === "All" || p.category === cat) &&
        (status === "all" || (status === "low" ? p.status !== "ok" : p.status === "out")) &&
        (!s || `${p.name} ${p.sku} ${p.supplier}`.toLowerCase().includes(s)),
    );
    const { key, dir } = sort;
    return out.sort((a, b) => {
      const x = sortValue(a, key), y = sortValue(b, key);
      if (x == null || y == null) return x == null ? (y == null ? 0 : 1) : -1; // blanks last
      const c = (typeof x === "string" ? x.localeCompare(y as string, undefined, { numeric: true }) : x - (y as number)) * dir;
      // ties: least stock relative to its reorder point first, then by name
      return c || a.onHand / Math.max(1, a.reorderPoint) - b.onHand / Math.max(1, b.reorderPoint) || a.name.localeCompare(b.name, undefined, { numeric: true });
    });
  }, [items, q, cat, status, sort]);

  if (error) return <LoadError error={error} retry={() => mutate()} />;
  if (!inv) return <Skeleton className="h-[480px]" />;

  const lows = items.filter((i) => i.status === "low"), outs = items.filter((i) => i.status === "out");
  const value = items.reduce((a, p) => a + p.onHand * (p.cost ?? 0), 0);
  const units = items.reduce((a, p) => a + p.onHand, 0);
  const suppliers = new Set(items.map((i) => i.supplier)).size;
  const cols = inv.hasCompetitorFeed ? COLS : COLS.filter((c) => c.key !== "competitorPrice");
  const toggle = (s: StatusFilter) => setStatus((cur) => (cur === s ? "all" : s));

  return (
    <Stale on={inv.storeId !== storeId}>
      <PageHead
        title={`${lows.length + outs.length} products need restocking`}
        sub={`${store ? `${store.name}, ${store.city}` : storeId} · ${int(items.length)} active SKUs from ${int(suppliers)} suppliers`}
      />
      <Kpis>
        <Kpi label="Active SKUs" value={int(items.length)} detail={`${cats.length} categories`} />
        <Kpi label="Stock value at cost" value={money(value)} detail={`${int(units)} units on hand`} />
        <Kpi label="Low stock" value={int(lows.length + outs.length)} detail={`At or below reorder point, incl. ${outs.length} out`} onClick={() => toggle("low")} active={status === "low"} />
        <Kpi label="Out of stock" value={int(outs.length)} onClick={() => toggle("out")} active={status === "out"} detail={outs.length ? outs.slice(0, 2).map((p) => p.name).join(", ") + (outs.length > 2 ? ` +${outs.length - 2} more` : "") : "None"} />
      </Kpis>

      <div className="mt-4">
        <div className="mb-3.5 flex flex-wrap items-center gap-2.5">
          <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search product, SKU or supplier" aria-label="Search inventory" autoComplete="off" className="field flex-[1_1_220px]" />
          <select value={cat} onChange={(e) => setCat(e.target.value)} aria-label="Category" className="field">
            <option value="All">All categories</option>
            {cats.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
          <Seg label="Stock status" value={status} onChange={setStatus} options={[{ value: "all", label: "All" }, { value: "low", label: "Low" }, { value: "out", label: "Out of stock" }]} />
        </div>

        <div className="overflow-hidden rounded-[14px] border border-line bg-panel">
          <div className="overflow-x-auto">
            <table className="tbl">
              <thead>
                <tr>
                  {cols.map((c) => (
                    <th key={c.key} className={c.num ? "n" : ""} aria-sort={sort.key === c.key ? (sort.dir > 0 ? "ascending" : "descending") : "none"}>
                      <button type="button" className="font-bold hover:text-ink" onClick={() => setSort((s) => ({ key: c.key, dir: s.key === c.key ? (-s.dir as 1 | -1) : 1 }))}>
                        {c.label}{sort.key === c.key ? (sort.dir > 0 ? " ▲" : " ▼") : ""}
                      </button>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.slice(0, limit).map((p) => {
                  const m = margin(p), gap = p.competitorPrice ? (p.price / p.competitorPrice - 1) * 100 : null;
                  return (
                    <tr key={p.productId}>
                      <td data-l="Product"><span><b>{p.name}</b><span className="block text-xs text-mute">{p.sku}</span></span></td>
                      <td data-l="Category">{p.category}</td>
                      <td data-l="Supplier">{p.supplier}</td>
                      <td data-l="In stock">
                        <div className="flex min-w-[120px] items-center gap-2">
                          <div className="h-1.5 min-w-[50px] flex-1 overflow-hidden rounded-[3px] bg-sub">
                            <i className="block h-full rounded-[3px]" style={{ width: `${Math.min(100, (p.onHand / Math.max(1, p.reorderPoint * 3)) * 100)}%`, background: statusColor(p.status) }} />
                          </div>
                          <b className="num w-[3ch] text-right">{p.onHand}</b>
                        </div>
                      </td>
                      <td data-l="Reorder at" className="n">{p.reorderPoint}</td>
                      <td data-l="Cost" className="n">{p.cost == null ? "—" : money2(p.cost)}</td>
                      <td data-l="Price" className="n">{money2(p.price)}</td>
                      {inv.hasCompetitorFeed && (
                        <td data-l="Competitor" className="n">
                          {p.competitorPrice == null ? "—" : (
                            <>{money2(p.competitorPrice)} <span className={`text-xs font-bold ${gap! > 0 ? "text-red" : "text-ok"}`}>{gap! > 0 ? "+" : ""}{gap!.toFixed(0)}%</span></>
                          )}
                        </td>
                      )}
                      <td data-l="Margin" className="n">{m == null ? "—" : `${m.toFixed(1)}%`}</td>
                      <td data-l="Status"><StatusTag status={p.status} /></td>
                    </tr>
                  );
                })}
                {!rows.length && (
                  <tr><td colSpan={cols.length} data-l=""><Empty className="w-full">No products match these filters.</Empty></td></tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

        <div className="mt-3 flex flex-wrap items-center gap-3 text-[13px] text-mute">
          <span>
            Showing {int(Math.min(limit, rows.length))} of {int(rows.length)} matching ({int(items.length)} total).{" "}
            {inv.hasCompetitorFeed
              ? "Competitor shows our price vs the latest competitor observation (red = we are dearer)."
              : "Competitor prices appear here once a competitor feed is loaded."}
          </span>
          {rows.length > limit && (
            <button type="button" className="btn btn-sm" onClick={() => setLimit((l) => l + PAGE)}>Show {Math.min(PAGE, rows.length - limit)} more</button>
          )}
        </div>
      </div>
    </Stale>
  );
}
