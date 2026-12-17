"use client";

import { useRouter } from "next/navigation";
import { useMemo, useRef, useState } from "react";
import { api } from "@/lib/api";
import { getSession } from "@/lib/auth/session";
import { computeBill, MAX_DISCOUNT_PCT } from "@/lib/billing";
import { money, money2 } from "@/lib/format";
import { useInventory, useNow, useOverview, useRefreshStore } from "@/lib/hooks";
import type { PaymentMethod, Receipt, StockItem } from "@/lib/api/types";
import { useConsole } from "../providers";
import { Empty, LoadError, PageHead, Seg, Skeleton } from "../ui";
import { ReceiptModal } from "./ReceiptModal";

const GRID_LIMIT = 48;
const PAYMENTS: { value: PaymentMethod; label: string }[] = [
  { value: "Cash", label: "Cash" },
  { value: "Card", label: "Card" },
  { value: "UPI", label: "UPI" },
];

export function BillingView() {
  const router = useRouter();
  const { storeId, store, cart, setQty, clearCart, discountPct, setDiscountPct, payment, setPayment } = useConsole();
  const { data: inv, error, mutate } = useInventory(storeId);
  const { data: overview } = useOverview(storeId);
  const refresh = useRefreshStore();
  const now = useNow(30000);
  const search = useRef<HTMLInputElement>(null);
  const panel = useRef<HTMLElement>(null);

  const [q, setQ] = useState("");
  const [cat, setCat] = useState("All");
  const [flash, setFlash] = useState("");
  const [busy, setBusy] = useState(false);
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const pendingBill = useRef<{ key: string; eventId: string } | null>(null);

  const items = useMemo(() => (inv?.items ?? []).slice().sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true })), [inv]);
  const byId = useMemo(() => new Map(items.map((i) => [i.productId, i])), [items]);
  const cats = useMemo(() => ["All", ...new Set(items.map((i) => i.category))].sort((a, b) => (a === "All" ? -1 : b === "All" ? 1 : a.localeCompare(b))), [items]);

  const filtered = useMemo(() => {
    const s = q.trim().toLowerCase();
    return items.filter((p) => (cat === "All" || p.category === cat) && (!s || p.name.toLowerCase().includes(s) || p.sku.toLowerCase().includes(s)));
  }, [items, q, cat]);

  const qtyOf = (id: string) => cart.find((l) => l.productId === id)?.qty ?? 0;

  function add(p: StockItem, delta = 1) {
    const want = qtyOf(p.productId) + delta;
    if (want > p.onHand) {
      setFlash(`Only ${p.onHand} ${p.name} in stock.`);
      return;
    }
    setFlash("");
    setQty(p.productId, want);
  }

  const lines = cart.flatMap((l) => {
    const p = byId.get(l.productId);
    return p ? [{ productId: p.productId, name: p.name, qty: l.qty, unitPrice: p.price, taxRate: p.taxRate }] : [];
  });
  const t = computeBill(lines, discountPct);

  async function bill() {
    if (!lines.length || busy) return;
    setBusy(true);
    setFlash("");
    const req = { lines: lines.map((l) => ({ productId: l.productId, qty: l.qty })), discountPct, payment };
    // One event id per bill, reused when the same bill is retried after an error, so the server records it once.
    // A changed cart, discount, payment or store is a different bill and gets a new id.
    const key = JSON.stringify([storeId, req]);
    if (pendingBill.current?.key !== key) pendingBill.current = { key, eventId: crypto.randomUUID() };
    try {
      const r = await api.createBill(storeId, { ...req, eventId: pendingBill.current.eventId });
      pendingBill.current = null;
      setReceipt(r);
      clearCart();
      refresh(storeId);
    } catch (e) {
      setFlash(e instanceof Error ? e.message : "Billing failed.");
    } finally {
      setBusy(false);
    }
  }

  if (error) return <LoadError error={error} retry={() => mutate()} />;

  return (
    <>
      {/* The title sits in the product column so the bill panel starts at the top and its Bill button stays on screen. */}
      <div className="grid items-start gap-4 md:grid-cols-[minmax(0,1fr)_360px] lg:grid-cols-[minmax(0,1fr)_420px]">
        <div>
          <PageHead title="Billing & POS" sub="Scan or search an item, set the quantity, then bill." />
          <div className="mb-3.5 flex flex-wrap items-center gap-2.5">
            <input
              ref={search}
              type="search"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              onKeyDown={(e) => {
                if (e.key !== "Enter") return;
                const s = q.trim().toLowerCase();
                const hit = items.find((p) => p.sku.toLowerCase() === s) ?? filtered[0];
                if (hit && hit.onHand > 0) {
                  add(hit);
                  setQ("");
                }
              }}
              placeholder="Search name or SKU, press Enter to add"
              aria-label="Search products"
              autoComplete="off"
              className="field flex-[1_1_220px]"
            />
          </div>
          <div className="flex gap-1.5 overflow-x-auto pt-0.5 pb-3 [scrollbar-width:none] md:flex-wrap md:overflow-visible" role="tablist" aria-label="Categories">
            {cats.map((c) => (
              <button
                key={c}
                type="button"
                role="tab"
                aria-selected={c === cat}
                onClick={() => setCat(c)}
                className={`min-h-[38px] flex-none rounded-full border px-3.5 py-1.5 text-sm font-semibold ${c === cat ? "border-ink bg-ink text-panel" : "border-line bg-panel hover:border-mark"}`}
              >
                {c}
              </button>
            ))}
          </div>

          {!inv ? (
            <div className="grid grid-cols-[repeat(auto-fill,minmax(160px,1fr))] gap-2.5">
              {Array.from({ length: 12 }, (_, i) => <Skeleton key={i} className="h-[118px] rounded-xl" />)}
            </div>
          ) : (
            <>
              <div className="grid grid-cols-[repeat(auto-fill,minmax(160px,1fr))] gap-2.5">
                {filtered.slice(0, GRID_LIMIT).map((p) => {
                  const inCart = qtyOf(p.productId);
                  return (
                    <button
                      key={p.productId}
                      type="button"
                      disabled={p.onHand <= 0}
                      onClick={() => add(p)}
                      className="relative flex min-h-[118px] flex-col gap-1.5 rounded-xl border border-line bg-panel px-3 pt-3 pb-2.5 text-left enabled:hover:border-mark enabled:hover:bg-sub disabled:opacity-50"
                    >
                      {inCart > 0 && <span className="absolute top-2 right-2 rounded-full bg-ink px-2 text-xs font-extrabold text-tag">×{inCart}</span>}
                      <span className="text-xs font-semibold text-mute">{p.category} · {p.sku}</span>
                      <span className="leading-tight font-bold">{p.name}</span>
                      <span className="mt-auto flex items-center justify-between gap-1">
                        <span className="num rounded-md bg-tag px-2 py-px font-extrabold whitespace-nowrap text-ink">{money2(p.price)}</span>
                        <span className="text-xs whitespace-nowrap text-mute">{p.onHand <= 0 ? "Out of stock" : `${p.onHand} in stock`}</span>
                      </span>
                    </button>
                  );
                })}
                {!filtered.length && <Empty className="col-span-full">No products match that search.</Empty>}
              </div>
              {filtered.length > GRID_LIMIT && (
                <p className="mt-3 text-[13px] text-mute">Showing {GRID_LIMIT} of {filtered.length.toLocaleString("en-IN")} products. Search or pick a category to narrow down.</p>
              )}
            </>
          )}
        </div>

        <section ref={panel} aria-label="Current bill" className="scroll-mt-4 flex flex-col overflow-hidden rounded-[14px] border border-line bg-panel md:sticky md:top-[84px] md:max-h-[calc(100vh-104px)]">
          <div className="flex items-start justify-between gap-2.5 border-b border-dashed border-line bg-sub px-[18px] py-3">
            <div className="min-w-0">
              <b className="text-[17px]">{overview?.nextInvoiceNo ?? "New bill"}</b>
              <small className="block truncate text-[13px] text-mute" suppressHydrationWarning>
                {store?.name ?? storeId} · {getSession().name}
                {now && ` · ${now.toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" })}`}
              </small>
            </div>
            <button type="button" className="btn btn-sm min-h-9 flex-none" disabled={!lines.length} onClick={() => { clearCart(); setFlash(""); }}>Clear</button>
          </div>

          <div className="min-h-[96px] flex-1 overflow-y-auto">
            {lines.length ? (
              t.lines.map((l) => {
                const p = byId.get(l.productId)!;
                return (
                  <div key={l.productId} className="grid grid-cols-[minmax(0,1fr)_auto_64px_24px] items-center gap-2 border-b border-line px-3 py-2.5 sm:grid-cols-[minmax(0,1fr)_auto_76px_28px] sm:px-[18px]">
                    <div className="text-sm font-semibold">
                      {l.name}
                      <small className="block font-medium text-mute">{money2(l.unitPrice)} each</small>
                    </div>
                    <div className="flex items-center rounded-lg border border-line">
                      <button type="button" aria-label={`Decrease ${l.name}`} onClick={() => add(p, -1)} className="h-[34px] w-8 text-base font-extrabold">−</button>
                      <span className="num w-7 text-center font-bold">{l.qty}</span>
                      <button type="button" aria-label={`Increase ${l.name}`} onClick={() => add(p, 1)} className="h-[34px] w-8 text-base font-extrabold">+</button>
                    </div>
                    <div className="num text-right font-bold whitespace-nowrap">{money2(l.amount)}</div>
                    <button type="button" aria-label={`Remove ${l.name}`} onClick={() => add(p, -l.qty)} className="h-[34px] w-7 text-lg text-mute hover:text-red">×</button>
                  </div>
                );
              })
            ) : (
              <Empty className="!py-6">No items yet.<br />Tap a product or scan a barcode to start the bill.</Empty>
            )}
          </div>

          <div className="num flex flex-col gap-1 border-t border-dashed border-line bg-sub px-[18px] py-3">
            <div className="flex items-center justify-between"><span>Subtotal · {t.items} item{t.items === 1 ? "" : "s"}</span><span>{money2(t.subtotal)}</span></div>
            <div className="flex items-center justify-between">
              <label htmlFor="disc">Discount (%)</label>
              <span>
                <input
                  id="disc"
                  type="number"
                  min={0}
                  max={MAX_DISCOUNT_PCT}
                  step={1}
                  value={discountPct}
                  onChange={(e) => setDiscountPct(Math.min(MAX_DISCOUNT_PCT, Math.max(0, Math.round(Number(e.target.value) || 0))))}
                  className="field min-h-[34px] w-[72px] px-2 py-1 text-right"
                />
                <span className="inline-block w-[84px] text-right">−{money2(t.discount)}</span>
              </span>
            </div>
            <div className="flex items-center justify-between">
              <span>GST{t.taxes.length ? ` (${t.taxes.map((x) => `${+(x.rate * 100).toFixed(1)}%`).join(", ")})` : ""}</span>
              <span>{money2(t.tax)}</span>
            </div>
            <div className="flex items-center justify-between"><span>Round off</span><span>{t.roundOff >= 0 ? "+" : "−"}{money2(Math.abs(t.roundOff))}</span></div>
            <div className="mt-1 flex items-center justify-between border-t border-line pt-1.5 text-2xl font-extrabold"><span>Total</span><span>{money(t.total)}</span></div>
          </div>

          <div className="flex flex-col gap-2 px-[18px] pt-3 pb-4">
            <Seg label="Payment method" value={payment} options={PAYMENTS} onChange={setPayment} className="w-full" />
            <div className="text-[13px] text-red empty:hidden" role="status">{flash}</div>
            <button type="button" className="btn btn-pri min-h-[54px] w-full text-[17px]" disabled={!lines.length || busy} onClick={bill}>
              {busy ? "Billing…" : t.total ? `Bill ${money(t.total)} · ${payment}` : "Bill"}
            </button>
          </div>
        </section>
      </div>

      {/* Phones: the bill sits below the product grid, so keep a shortcut to it on screen. */}
      {lines.length > 0 && <div className="h-20 md:hidden" aria-hidden />}
      {lines.length > 0 && (
        <div className="fixed inset-x-0 bottom-0 z-20 border-t border-line bg-panel/95 px-4 py-3 backdrop-blur md:hidden">
          <button type="button" className="btn btn-pri min-h-[50px] w-full" onClick={() => panel.current?.scrollIntoView({ behavior: "smooth" })}>
            View bill · {t.items} item{t.items === 1 ? "" : "s"} · {money(t.total)}
          </button>
        </div>
      )}

      {receipt && (
        <ReceiptModal
          receipt={receipt}
          store={store}
          onNew={() => {
            setReceipt(null);
            search.current?.focus();
          }}
          onClose={() => {
            setReceipt(null);
            router.push("/");
          }}
        />
      )}
    </>
  );
}
