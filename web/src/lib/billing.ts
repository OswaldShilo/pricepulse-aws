import type { BillRequest, ReceiptLine } from "./api/types";

export const MAX_DISCOUNT_PCT = 50;

export interface PricedLine {
  productId: string;
  name: string;
  qty: number;
  unitPrice: number;
  taxRate: number;
}

export interface BillTotals {
  lines: ReceiptLine[];
  items: number;
  subtotal: number;
  discount: number;
  /** GST grouped by slab, ascending. */
  taxes: { rate: number; amount: number }[];
  tax: number;
  roundOff: number;
  total: number;
}

const r2 = (n: number) => Math.round(n * 100) / 100;

/**
 * Bill maths shared by the till UI and the demo adapter (the live API recomputes server-side).
 * The bill discount is spread across lines before GST, and GST is charged at each product's slab.
 */
export function computeBill(lines: PricedLine[], discountPct: number): BillTotals {
  const pct = Math.min(MAX_DISCOUNT_PCT, Math.max(0, discountPct || 0)) / 100;
  const out: ReceiptLine[] = lines.map((l) => ({ ...l, amount: r2(l.unitPrice * l.qty) }));
  const subtotal = r2(out.reduce((a, l) => a + l.amount, 0));
  const slabs = new Map<number, number>();
  for (const l of out) slabs.set(l.taxRate, (slabs.get(l.taxRate) ?? 0) + l.amount * (1 - pct) * l.taxRate);
  const taxes = [...slabs.entries()]
    .filter(([rate]) => rate > 0)
    .sort((a, b) => a[0] - b[0])
    .map(([rate, amount]) => ({ rate, amount: r2(amount) }));
  const discount = r2(subtotal * pct);
  const tax = r2(taxes.reduce((a, t) => a + t.amount, 0));
  const raw = r2(subtotal - discount + tax);
  const total = Math.round(raw);
  return {
    lines: out,
    items: out.reduce((a, l) => a + l.qty, 0),
    subtotal,
    discount,
    taxes,
    tax,
    roundOff: r2(total - raw),
    total,
  };
}

export const validateBill = (b: BillRequest) =>
  b.lines.length > 0 && b.lines.every((l) => Number.isInteger(l.qty) && l.qty > 0);
