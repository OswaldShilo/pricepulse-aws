/**
 * Demo adapter: answers every DataApi call from the local seed files, doing in the browser the
 * aggregation the Athena queries over the Gold tables will do in live mode.
 */
import { computeBill, validateBill } from "@/lib/billing";
import { getSession } from "@/lib/auth/session";
import { addDays, dateLabel, dayLabel, DOW, MON, rangeLabel } from "@/lib/format";
import type {
  BillSummary,
  CategoryRevenue,
  DataApi,
  DayStats,
  Overview,
  ProductSales,
  Receipt,
  SalesPeriod,
  SalesReport,
  Store,
} from "../types";
import { answerQuestion } from "./assistant";
import { byUrgency, type DemoOrder, type DemoStore, loadMeta, loadProducts, loadStore, loadStores, stockItems } from "./seed";

type Products = Awaited<ReturnType<typeof loadProducts>>;

const day = (o: DemoOrder) => o.t.slice(0, 10);
const inRange = (o: DemoOrder, a: string, b: string) => day(o) >= a && day(o) <= b;
const orderRevenue = (o: DemoOrder) => o.lines.reduce((s, l) => s + l.amount, 0);
const orderUnits = (o: DemoOrder) => o.lines.reduce((s, l) => s + l.qty, 0);

function totals(orders: DemoOrder[]): DayStats {
  return {
    revenue: orders.reduce((s, o) => s + orderRevenue(o), 0),
    bills: orders.length,
    units: orders.reduce((s, o) => s + orderUnits(o), 0),
  };
}

function productSales(orders: DemoOrder[], products: Products): ProductSales[] {
  const m = new Map<string, ProductSales>();
  for (const o of orders)
    for (const l of o.lines) {
      let r = m.get(l.productId);
      if (!r) {
        const p = products.get(l.productId);
        r = { productId: l.productId, name: p?.name ?? l.productId, sku: p?.sku ?? "", category: p?.category ?? "Uncategorised", units: 0, revenue: 0 };
        m.set(l.productId, r);
      }
      r.units += l.qty;
      r.revenue += l.amount;
    }
  return [...m.values()].sort((a, b) => b.revenue - a.revenue);
}

function categoryRevenue(sales: ProductSales[]): CategoryRevenue[] {
  const m = new Map<string, number>();
  for (const s of sales) m.set(s.category, (m.get(s.category) ?? 0) + s.revenue);
  return [...m.entries()].map(([category, revenue]) => ({ category, revenue })).sort((a, b) => b.revenue - a.revenue);
}

function cumulativeByHour(orders: DemoOrder[]) {
  const h = new Array(24).fill(0);
  for (const o of orders) h[Number(o.t.slice(11, 13))] += orderRevenue(o);
  for (let i = 1; i < 24; i++) h[i] += h[i - 1];
  return h;
}

const invoiceNo = (storeId: string, seq: number) => `INV-${storeId}-${String(seq).padStart(6, "0")}`;

function lastDayOfMonth(s: string) {
  const [y, m] = s.split("-").map(Number);
  return new Date(Date.UTC(y, m, 0)).toISOString().slice(0, 10);
}
const monthStart = (s: string, back: number) => {
  const [y, m] = s.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1 - back, 1)).toISOString().slice(0, 10);
};

interface Window {
  name: string;
  a: string;
  b: string;
  pa: string;
  pb: string;
  previousLabel: string;
  bucketUnit: string;
  bucket: (date: string) => { key: string; label: string; longLabel: string };
}

function periodWindow(period: SalesPeriod, asOf: string): Window {
  switch (period) {
    case "week":
      return {
        name: "Last 7 days", a: addDays(asOf, -6), b: asOf, pa: addDays(asOf, -13), pb: addDays(asOf, -7),
        previousLabel: "the week before", bucketUnit: "day",
        bucket: (s) => ({ key: s, label: `${DOW[new Date(s + "T00:00:00Z").getUTCDay()]} ${Number(s.slice(8))}`, longLabel: dayLabel(s) }),
      };
    case "month": {
      const a = addDays(asOf, -29);
      return {
        name: "Last 30 days", a, b: asOf, pa: addDays(asOf, -59), pb: addDays(asOf, -30),
        previousLabel: "the 30 days before", bucketUnit: "day",
        // month name on the first bar and wherever a new month starts
        bucket: (s) => {
          const d = Number(s.slice(8));
          return { key: s, label: s === a || d === 1 ? `${d} ${MON[Number(s.slice(5, 7)) - 1]}` : String(d), longLabel: dayLabel(s) };
        },
      };
    }
    case "quarter": {
      const a = addDays(asOf, -90);
      return {
        name: "Last 13 weeks", a, b: asOf, pa: addDays(asOf, -181), pb: addDays(asOf, -91),
        previousLabel: "the 13 weeks before", bucketUnit: "week",
        bucket: (s) => {
          const i = Math.floor((Date.parse(s) - Date.parse(a)) / 6048e5);
          const start = addDays(a, i * 7);
          const label = `${Number(start.slice(8))} ${MON[Number(start.slice(5, 7)) - 1]}`;
          return { key: String(i), label, longLabel: `w/c ${label}` };
        },
      };
    }
    case "year": {
      // the last 12 complete months
      const endsMonth = lastDayOfMonth(asOf) === asOf;
      const b = endsMonth ? asOf : addDays(monthStart(asOf, 0), -1);
      const a = monthStart(b, 11);
      return {
        name: "Last 12 months", a, b, pa: monthStart(b, 23), pb: addDays(a, -1),
        previousLabel: "the 12 months before", bucketUnit: "month",
        bucket: (s) => ({ key: s.slice(0, 7), label: MON[Number(s.slice(5, 7)) - 1], longLabel: `${MON[Number(s.slice(5, 7)) - 1]} ${s.slice(0, 4)}` }),
      };
    }
  }
}

async function ctx(storeId: string) {
  const [store, products] = await Promise.all([loadStore(storeId), loadProducts()]);
  return { store, products };
}

function recentBills(store: DemoStore, n: number): BillSummary[] {
  return store.orders
    .slice(-n)
    .reverse()
    .map((o) => ({ invoiceNo: o.id, time: o.t, items: orderUnits(o), payment: o.pay, total: orderRevenue(o) }));
}

export const demoApi: DataApi = {
  async getSourceInfo() {
    const m = await loadMeta();
    return { mode: "demo", freshness: `Seed data as of ${dateLabel(m.asOf)}`, source: "Local seed · source CSV extract" };
  },

  async listStores(): Promise<Store[]> {
    const rows = await loadStores();
    return rows.filter((s) => s.active).map(({ id, name, city, country, type, timezone }) => ({ id, name, city, country, type, timezone }));
  },

  async getOverview(storeId): Promise<Overview> {
    const { store, products } = await ctx(storeId);
    const date = store.asOf, compareDate = addDays(date, -7);
    const todays = store.orders.filter((o) => day(o) === date);
    const before = store.orders.filter((o) => day(o) === compareDate);
    const sales = productSales(todays, products);
    const stock = stockItems(store, products);
    const lows = stock.filter((s) => s.status !== "ok").sort(byUrgency);
    return {
      storeId,
      date,
      compareDate,
      isToday: false,
      today: totals(todays),
      compare: totals(before),
      hourly: { today: cumulativeByHour(todays), compare: cumulativeByHour(before) },
      categories: categoryRevenue(sales),
      topProducts: [...sales].sort((a, b) => b.units - a.units || b.revenue - a.revenue).slice(0, 6),
      lowStock: { items: lows.slice(0, 5), lowCount: lows.length, outCount: lows.filter((s) => s.status === "out").length },
      recentBills: recentBills(store, 4),
      nextInvoiceNo: invoiceNo(storeId, store.invoiceSeq),
    };
  },

  async getInventory(storeId) {
    const [{ store, products }, meta] = await Promise.all([ctx(storeId), loadMeta()]);
    return { storeId, asOf: store.asOf, items: stockItems(store, products), hasCompetitorFeed: !!meta.competitorFeed };
  },

  async getSalesReport(storeId, period): Promise<SalesReport> {
    const { store, products } = await ctx(storeId);
    const w = periodWindow(period, store.asOf);
    const cur = store.orders.filter((o) => inRange(o, w.a, w.b));
    const prev = store.orders.filter((o) => inRange(o, w.pa, w.pb));

    // every bucket in the window, including empty ones
    const buckets = new Map<string, { label: string; longLabel: string; revenue: number }>();
    for (let s = w.a; s <= w.b; s = addDays(s, 1)) {
      const { key, label, longLabel } = w.bucket(s);
      if (!buckets.has(key)) buckets.set(key, { label, longLabel, revenue: 0 });
    }
    for (const o of cur) buckets.get(w.bucket(day(o)).key)!.revenue += orderRevenue(o);

    const sales = productSales(cur, products);
    return {
      storeId,
      period,
      name: w.name,
      label: rangeLabel(w.a, w.b),
      previousLabel: w.previousLabel,
      bucketUnit: w.bucketUnit,
      current: totals(cur),
      previous: totals(prev),
      buckets: [...buckets.values()],
      products: sales,
      categories: categoryRevenue(sales),
    };
  },

  async createBill(storeId, bill): Promise<Receipt> {
    if (!validateBill(bill)) throw new Error("The bill has no valid lines.");
    const { store, products } = await ctx(storeId);
    const priced = bill.lines.map((l) => {
      const p = products.get(l.productId), s = store.stock.get(l.productId);
      if (!p || !s) throw new Error(`${l.productId} is not stocked in ${storeId}.`);
      if (l.qty > s.onHand) throw new Error(`Only ${s.onHand} ${p.name} in stock.`);
      return { productId: p.id, name: p.name, qty: l.qty, unitPrice: store.prices[p.id] ?? p.price, taxRate: p.taxRate };
    });
    const t = computeBill(priced, bill.discountPct);
    const now = new Date();
    const hhmm = `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`;
    const no = invoiceNo(storeId, store.invoiceSeq++);
    const factor = t.subtotal ? (t.subtotal - t.discount) / t.subtotal : 1;

    for (const l of priced) store.stock.get(l.productId)!.onHand -= l.qty;
    // Demo mode treats the seed's last day as "today", so new bills land on that day.
    store.orders.push({
      id: no,
      t: `${store.asOf}T${hhmm}`,
      pay: bill.payment,
      lines: t.lines.map((l) => ({ productId: l.productId, qty: l.qty, amount: Math.round(l.amount * factor * 100) / 100 })),
    });

    return {
      invoiceNo: no,
      storeId,
      issuedAt: now.toISOString(),
      cashier: getSession().name,
      lines: t.lines,
      items: t.items,
      subtotal: t.subtotal,
      discountPct: bill.discountPct,
      discount: t.discount,
      taxes: t.taxes,
      tax: t.tax,
      roundOff: t.roundOff,
      total: t.total,
      payment: bill.payment,
    };
  },

  async askAssistant(storeId, question) {
    const [overview, inventory, stores] = await Promise.all([
      demoApi.getOverview(storeId),
      demoApi.getInventory(storeId),
      demoApi.listStores(),
    ]);
    await new Promise((r) => setTimeout(r, 650));
    return answerQuestion(question, { overview, inventory, store: stores.find((s) => s.id === storeId) });
  },
};
