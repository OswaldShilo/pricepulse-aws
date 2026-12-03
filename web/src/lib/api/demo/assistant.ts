/**
 * Scripted answers for "Ask PricePulse" in demo mode, computed from the same figures the
 * dashboard shows. In live mode the question goes to the API (Bedrock + Athena over Gold).
 */
import { change, dayLabel, hourLabel, money, weekday } from "@/lib/format";
import type { AssistantReply, InventoryReport, Overview, Store } from "../types";

interface Ctx {
  overview: Overview;
  inventory: InventoryReport;
  store?: Store;
}

const pctOf = (v: number, total: number) => `${total ? ((v / total) * 100).toFixed(0) : 0}%`;

export function answerQuestion(question: string, { overview: o, inventory, store }: Ctx): AssistantReply {
  const q = question.toLowerCase();
  const name = store?.name ?? o.storeId;
  const when = o.isToday ? "today" : `on ${dayLabel(o.date)}`;
  const catTotal = o.categories.reduce((a, c) => a + c.revenue, 0);

  if (/reorder|low|stock|out of/.test(q)) {
    const lows = inventory.items
      .filter((i) => i.status !== "ok")
      .sort((a, b) => a.onHand / Math.max(1, a.reorderPoint) - b.onHand / Math.max(1, b.reorderPoint));
    if (!lows.length) return { answer: `Nothing in ${name} is at or below its reorder point.`, sources: ["gold_fact_inventory_daily"] };
    const outs = lows.filter((i) => i.status === "out");
    const bySupplier = new Map<string, number>();
    for (const l of lows) bySupplier.set(l.supplier, (bySupplier.get(l.supplier) ?? 0) + 1);
    const [topSup, topSupN] = [...bySupplier.entries()].sort((a, b) => b[1] - a[1])[0];
    return {
      answer:
        `${lows.length} products in ${name} are at or below their reorder point. Most urgent: ` +
        lows.slice(0, 3).map((p) => `${p.name} (${p.onHand} left, reorder at ${p.reorderPoint})`).join("; ") +
        `. ${outs.length ? `${outs.length} ${outs.length === 1 ? "is" : "are"} already out of stock. ` : ""}` +
        `${topSup} supplies the most of them (${topSupN}), so one order there covers the biggest share.`,
      sources: ["gold_fact_inventory_daily", "gold_dim_products", "gold_dim_suppliers"],
    };
  }

  if (/compet|price|cheap|expensive/.test(q)) {
    const priced = inventory.items.filter((i) => i.competitorPrice != null);
    if (!priced.length)
      return {
        answer: "There is no competitor price feed loaded for this store yet, so I can't compare prices. Once the simulated competitor feed lands in Gold, this will rank the widest gaps.",
        sources: ["gold_fact_competitor_pricing"],
      };
    const above = priced.filter((i) => i.price > i.competitorPrice!).sort((a, b) => b.price / b.competitorPrice! - a.price / a.competitorPrice!);
    return {
      answer:
        `${above.length} of ${priced.length} products with a competitor observation are priced above it. The widest gaps: ` +
        above.slice(0, 3).map((p) => `${p.name} at ${money(p.price)} vs ${money(p.competitorPrice!)} (+${((p.price / p.competitorPrice! - 1) * 100).toFixed(1)}%)`).join("; ") + ".",
      sources: ["gold_fact_competitor_pricing", "gold_dim_products"],
    };
  }

  if (/categor|lead/.test(q)) {
    const c = o.categories;
    if (!c.length) return { answer: `There were no sales in ${name} ${when}.`, sources: ["gold_fact_sales"] };
    return {
      answer:
        `${c[0].category} leads ${when} with ${money(c[0].revenue)}, ${pctOf(c[0].revenue, catTotal)} of item sales` +
        (c[1] ? `, followed by ${c[1].category} (${pctOf(c[1].revenue, catTotal)})` : "") +
        (c[2] ? ` and ${c[2].category} (${pctOf(c[2].revenue, catTotal)})` : "") + ".",
      sources: ["gold_fact_sales", "gold_dim_products"],
    };
  }

  if (/top|best|most|sell/.test(q)) {
    const t = [...o.topProducts].sort((a, b) => b.revenue - a.revenue);
    if (!t.length) return { answer: `Nothing sold in ${name} ${when}.`, sources: ["gold_fact_sales"] };
    return {
      answer:
        `By revenue, the top sellers in ${name} ${when} are ` +
        t.slice(0, 3).map((p) => `${p.name} (${p.units} units, ${money(p.revenue)})`).join(", ") +
        `. By units, ${o.topProducts[0].name} leads with ${o.topProducts[0].units}.`,
      sources: ["gold_fact_sales", "gold_dim_products"],
    };
  }

  if (/sale|revenue|today|why|up|down/.test(q)) {
    const ch = change(o.today.revenue, o.compare.revenue);
    const h = o.hourly.today;
    let peak = 0;
    for (let i = 1; i < h.length; i++) if (h[i] - h[i - 1] > h[peak] - (peak ? h[peak - 1] : 0)) peak = i;
    const lead = o.categories[0];
    return {
      answer:
        `${name} took ${money(o.today.revenue)} across ${o.today.bills} bills ${when}` +
        (ch == null ? "." : `, ${ch >= 0 ? "up" : "down"} ${Math.abs(ch).toFixed(1)}% on the previous ${weekday(o.compareDate)} (${money(o.compare.revenue)}).`) +
        (lead ? ` ${lead.category} was the biggest contributor at ${pctOf(lead.revenue, catTotal)} of item sales.` : "") +
        (o.today.revenue ? ` The busiest hour was ${hourLabel(peak)} to ${hourLabel((peak + 1) % 24)}.` : ""),
      sources: ["gold_agg_daily_sales", "gold_fact_sales"],
    };
  }

  return {
    answer: "I can't answer that in demo mode. Once Bedrock is connected, this question will be turned into an Athena query over the Gold tables for this store.",
    sources: ["demo"],
  };
}
