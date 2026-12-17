"use client";

import Link from "next/link";
import { isDemo } from "@/lib/config";
import { clockTime, count, dayLabel, int, money, weekday } from "@/lib/format";
import { useNow, useOverview } from "@/lib/hooks";
import { CategoryDonut, DayLineChart } from "../charts";
import { PlusIcon } from "../shell/icons";
import { useConsole } from "../providers";
import { BarRow, CardHead, Delta, Empty, Kpi, Kpis, LoadError, PageHead, Skeleton, Stale, StatusTag } from "../ui";
import { AskPanel } from "./AskPanel";

export function OverviewView() {
  const { storeId, store, cart } = useConsole();
  const { data: o, error, mutate } = useOverview(storeId);
  const now = useNow(60000);

  if (error) return <LoadError error={error} retry={() => mutate()} />;
  if (!o) return <OverviewSkeleton />;

  const h = now?.getHours() ?? 12;
  const greet = h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
  const vs = `vs last ${weekday(o.compareDate)}`;
  const when = o.isToday ? "so far today" : `on ${dayLabel(o.date)}`;
  const R = o.today.revenue, L = o.compare.revenue;
  const avg = o.today.bills ? R / o.today.bills : 0, avgL = o.compare.bills ? L / o.compare.bills : 0;
  const ch = L ? (R / L - 1) * 100 : null;
  const top = o.topProducts, topMax = top[0]?.units ?? 1;
  const cartItems = cart.reduce((a, l) => a + l.qty, 0);

  return (
    <Stale on={o.storeId !== storeId}>
      <PageHead
        title={`${money(R)} in sales ${when}`}
        sub={
          <>
            {greet}. {store?.name ?? storeId}{" "}
            {ch == null ? "had no sales on the comparison day." : <>is {ch >= 0 ? "up" : "down"} {Math.abs(ch).toFixed(1)}% vs {o.isToday ? `last ${weekday(o.compareDate)} at the same time` : `${dayLabel(o.compareDate)}, the same day last week`}.</>}
            {isDemo && !o.isToday && <span className="text-mute"> Demo shows the latest full trading day in the seed data.</span>}
          </>
        }
      >
        <Link href="/billing" className="btn btn-pri"><PlusIcon />Create invoice</Link>
      </PageHead>

      <Kpis>
        <Kpi hero label={o.isToday ? "Today's sales" : `Sales, ${dayLabel(o.date)}`} value={money(R)} detail={<><Delta a={R} b={L} onHero /> {vs}</>} />
        <Kpi label="Bills" value={int(o.today.bills)} detail={<><Delta a={o.today.bills} b={o.compare.bills} /> {vs}</>} />
        <Kpi label="Average bill" value={money(avg)} detail={<><Delta a={avg} b={avgL} /> {vs}</>} />
        <Kpi label="Items sold" value={int(o.today.units)} detail={<><Delta a={o.today.units} b={o.compare.units} /> {vs}</>} />
        <Kpi label="Low stock" value={int(o.lowStock.lowCount)} detail={`incl. ${o.lowStock.outCount} out of stock`} href="/inventory?status=low" />
      </Kpis>

      <div className="mt-4 grid gap-4 md:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <div className="card">
          <CardHead title="Sales by hour" sub={`Running total, ${dayLabel(o.date)} vs ${dayLabel(o.compareDate)}`} />
          <DayLineChart today={o.hourly.today} compare={o.hourly.compare} todayLabel={o.isToday ? "Today" : weekday(o.date)} compareLabel={`Last ${weekday(o.compareDate)}`} />
        </div>
        <div className="card flex flex-col">
          <CardHead title="Sales by category" sub={o.isToday ? "Today" : dayLabel(o.date)} />
          <div className="flex flex-1 items-center">
            <div className="w-full"><CategoryDonut parts={o.categories} /></div>
          </div>
        </div>
      </div>

      <div className="mt-4 grid gap-4 md:grid-cols-2 lg:grid-cols-3">
        <div className="card">
          <CardHead title={o.isToday ? "Most sold today" : "Most sold"} sub="By units" />
          <div className="flex flex-col gap-2.5">
            {top.length ? top.map((p, i) => (
              <BarRow key={p.productId} rank={i + 1} name={p.name} pct={(p.units / topMax) * 100} value={count(p.units, "unit")} sub={money(p.revenue)} />
            )) : <Empty>No sales yet.</Empty>}
          </div>
        </div>

        <div className="card">
          <CardHead title="Low stock alerts">
            <Link href="/inventory?status=low" className="btn btn-sm">View all</Link>
          </CardHead>
          {o.lowStock.items.length ? (
            o.lowStock.items.map((p) => (
              <Link
                key={p.productId}
                href={`/inventory?q=${encodeURIComponent(p.sku)}`}
                className="-mx-2 grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2.5 rounded-lg border-b border-line px-2 py-2.5 last:border-b-0 hover:bg-sub"
              >
                <div className="min-w-0">
                  <b className="block truncate font-semibold">{p.name}</b>
                  <small className="text-mute">{p.onHand} left · reorder at {p.reorderPoint} · {p.supplier}</small>
                </div>
                <StatusTag status={p.status} />
              </Link>
            ))
          ) : (
            <Empty>All products are above their reorder point.</Empty>
          )}
        </div>

        <div className="card flex flex-col gap-3.5 md:col-span-2 lg:col-span-1">
          <CardHead title="Billing" sub={cartItems ? `${cartItems} item${cartItems > 1 ? "s" : ""} on the open bill` : `Next: ${o.nextInvoiceNo}`} className="!mb-0" />
          <Link href="/billing" className="btn btn-pri min-h-[54px] w-full text-[17px]">Create invoice</Link>
          <div>
            <div className="mb-0.5 text-[13px] font-semibold text-mute">Recent bills</div>
            {o.recentBills.map((b) => (
              <div key={b.invoiceNo} className="grid grid-cols-[minmax(0,1fr)_auto] border-b border-line py-[9px] text-sm last:border-b-0">
                <span className="truncate">
                  {b.invoiceNo}
                  <br />
                  <small className="text-mute">{b.time.slice(0, 10) === o.date ? "" : `${dayLabel(b.time)} · `}{clockTime(b.time)} · {count(b.items, "item")} · {b.payment}</small>
                </span>
                <b className="num whitespace-nowrap">{money(b.total)}</b>
              </div>
            ))}
          </div>
        </div>
      </div>

      <div className="mt-4">
        <AskPanel storeId={storeId} />
      </div>
      <p className="mt-6 text-[13px] text-mute">
        Sales are item sales after line discounts, before GST, from completed orders.
        {isDemo && " Demo mode: chat replies are scripted from the seed data. In the build, questions go to Bedrock with context from the Gold tables."}
      </p>
    </Stale>
  );
}

function OverviewSkeleton() {
  return (
    <div aria-busy="true" aria-label="Loading overview">
      <Skeleton className="mb-[18px] h-16 w-2/3 border-0 bg-transparent" />
      <div className="grid grid-cols-[repeat(auto-fit,minmax(170px,1fr))] gap-3">
        {Array.from({ length: 5 }, (_, i) => <Skeleton key={i} className="h-[92px]" />)}
      </div>
      <div className="mt-4 grid gap-4 md:grid-cols-[2fr_1fr]">
        <Skeleton className="h-[370px]" />
        <Skeleton className="h-[370px]" />
      </div>
    </div>
  );
}
