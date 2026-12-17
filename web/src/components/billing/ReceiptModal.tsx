"use client";

import { type ReactNode, useEffect, useRef } from "react";
import { money2 } from "@/lib/format";
import { isDemo } from "@/lib/config";
import type { Receipt, Store } from "@/lib/api/types";

const f2 = (n: number) => n.toFixed(2);

function Row({ l, r, className = "" }: { l: ReactNode; r: ReactNode; className?: string }) {
  return (
    <div className={`flex justify-between gap-2.5 ${className}`}>
      <span>{l}</span>
      <span className="whitespace-nowrap">{r}</span>
    </div>
  );
}
const Hr = () => <hr className="my-2.5 border-0 border-t border-dashed border-[#999]" />;

export function ReceiptModal({ receipt, store, onNew, onClose }: { receipt: Receipt; store: Store | null; onNew: () => void; onClose: () => void }) {
  const newBtn = useRef<HTMLButtonElement>(null);
  const at = new Date(receipt.issuedAt);

  const onNewRef = useRef(onNew);
  useEffect(() => {
    onNewRef.current = onNew;
  });

  useEffect(() => {
    newBtn.current?.focus();
    const esc = (e: KeyboardEvent) => e.key === "Escape" && onNewRef.current();
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, []);

  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/45 p-4" onClick={(e) => e.target === e.currentTarget && onNew()}>
      <div role="dialog" aria-modal="true" aria-label="Receipt" className="max-h-[calc(100vh-32px)] w-[min(380px,100%)] overflow-y-auto rounded-md bg-receipt px-[22px] pt-[22px] pb-[18px] font-mono text-[13px] leading-normal text-[#1b1b1b] shadow-[0_20px_50px_rgba(0,0,0,.3)]">
        <h3 className="m-0 text-center text-base font-semibold">PricePulse {store?.name}</h3>
        <div className="text-center">{store?.city} · Store {receipt.storeId}</div>
        <Hr />
        <Row l={receipt.invoiceNo} r={at.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" })} />
        <Row l={`Cashier ${receipt.cashier}`} r={at.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" })} />
        <Hr />
        {receipt.lines.map((l) => (
          <div key={l.productId}>
            <div>{l.name}</div>
            <Row l={<>&nbsp;&nbsp;{l.qty} × {f2(l.unitPrice)}</>} r={f2(l.amount)} />
          </div>
        ))}
        <Hr />
        <Row l="Subtotal" r={f2(receipt.subtotal)} />
        {receipt.discount > 0 && <Row l={`Discount ${receipt.discountPct}%`} r={`-${f2(receipt.discount)}`} />}
        {receipt.taxes.map((t) => <Row key={t.rate} l={`GST ${+(t.rate * 100).toFixed(1)}%`} r={f2(t.amount)} />)}
        <Row l="Round off" r={f2(receipt.roundOff)} />
        <Hr />
        <Row className="text-base font-semibold" l="TOTAL" r={money2(receipt.total)} />
        <Row l="Paid by" r={receipt.payment} />
        <Hr />
        <div className="text-center">{receipt.items} items · Thank you for shopping</div>
        {receipt.duplicate && <div className="text-center font-semibold">Already billed: reprint of the original receipt</div>}
        {isDemo && <div className="text-center text-[#777]">Demo receipt</div>}
        <div className="mt-4 flex gap-2 font-sans">
          <button type="button" className="btn flex-1 border-[#ddd] bg-white text-[#1b1b1b]" onClick={onClose}>Back to overview</button>
          <button type="button" ref={newBtn} className="btn btn-pri flex-1" onClick={onNew}>New bill</button>
        </div>
      </div>
    </div>
  );
}
