/**
 * Loads the seed files produced by `npm run seed` (../scripts/build_seed.py) from /public/seed and
 * keeps a per-store in-memory working copy, so bills rung up in demo mode move stock and sales
 * for the rest of the browser session.
 */
import type { StockItem, StockStatus } from "../types";

interface SeedProduct {
  id: string;
  sku: string;
  name: string;
  category: string;
  brand: string;
  supplierId: string;
  supplier: string;
  cost: number | null;
  price: number;
  taxRate: number;
  unit: string;
  active: boolean;
}

export interface SeedStoreRow {
  id: string;
  name: string;
  city: string;
  country: string;
  type: string;
  timezone: string;
  opened: string;
  active: boolean;
}

interface SeedMeta {
  asOf: string;
  generatedAt: string;
  source: string;
  competitorFeed: string | null;
}

interface SeedStoreFile {
  storeId: string;
  asOf: string;
  stock: [string, number, number, number, number | null][];
  prices: Record<string, number>;
  orders: [string, string, string, [string, number, number][]][];
}

export interface DemoOrder {
  id: string;
  /** LocalTime */
  t: string;
  pay: string;
  lines: { productId: string; qty: number; amount: number }[];
}

export interface DemoStore {
  storeId: string;
  asOf: string;
  stock: Map<string, { onHand: number; reorder: number; competitor: number | null }>;
  prices: Record<string, number>;
  /** Sorted by time ascending. */
  orders: DemoOrder[];
  invoiceSeq: number;
}

const BASE = "/seed";

async function getJson<T>(path: string): Promise<T> {
  const res = await fetch(`${BASE}/${path}`);
  if (!res.ok) throw new Error(`Demo seed ${path} not found (${res.status}). Run "npm run seed".`);
  return res.json() as Promise<T>;
}

let productsP: Promise<Map<string, SeedProduct>> | null = null;
let storesP: Promise<SeedStoreRow[]> | null = null;
let metaP: Promise<SeedMeta> | null = null;
const storeP = new Map<string, Promise<DemoStore>>();

export const loadMeta = () => (metaP ??= getJson<SeedMeta>("meta.json"));
export const loadStores = () => (storesP ??= getJson<SeedStoreRow[]>("stores.json"));
export const loadProducts = () =>
  (productsP ??= getJson<SeedProduct[]>("products.json").then((l) => new Map(l.map((p) => [p.id, p]))));

export function loadStore(storeId: string): Promise<DemoStore> {
  let p = storeP.get(storeId);
  if (!p) {
    p = getJson<SeedStoreFile>(`stores/${encodeURIComponent(storeId)}.json`).then((f) => ({
      storeId: f.storeId,
      asOf: f.asOf,
      stock: new Map(f.stock.map(([pid, onHand, , reorder, competitor]) => [pid, { onHand, reorder, competitor }])),
      prices: f.prices,
      orders: f.orders.map(([id, t, pay, lines]) => ({
        id,
        t,
        pay,
        lines: lines.map(([productId, qty, amount]) => ({ productId, qty, amount })),
      })),
      invoiceSeq: f.orders.length + 1,
    }));
    p.catch(() => storeP.delete(storeId));
    storeP.set(storeId, p);
  }
  return p;
}

export const stockStatus = (onHand: number, reorder: number): StockStatus =>
  onHand <= 0 ? "out" : onHand <= reorder ? "low" : "ok";

export function stockItems(store: DemoStore, products: Map<string, SeedProduct>): StockItem[] {
  const out: StockItem[] = [];
  for (const [pid, s] of store.stock) {
    const p = products.get(pid);
    if (!p) continue;
    out.push({
      productId: p.id,
      sku: p.sku,
      name: p.name,
      category: p.category,
      supplier: p.supplier,
      unit: p.unit,
      price: store.prices[pid] ?? p.price,
      cost: p.cost,
      taxRate: p.taxRate,
      onHand: s.onHand,
      reorderPoint: s.reorder,
      status: stockStatus(s.onHand, s.reorder),
      competitorPrice: s.competitor,
    });
  }
  return out;
}

/** Most urgent first: lowest stock relative to its reorder point. */
export const byUrgency = (a: StockItem, b: StockItem) =>
  a.onHand / Math.max(1, a.reorderPoint) - b.onHand / Math.max(1, b.reorderPoint);
