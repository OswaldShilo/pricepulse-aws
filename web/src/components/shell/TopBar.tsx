"use client";

import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { isDemo } from "@/lib/config";
import { useNow } from "@/lib/hooks";
import { useConsole } from "../providers";
import { ChevronIcon } from "./icons";
import { pageName } from "./nav";

const typeLabel = (t: string) => t.charAt(0) + t.slice(1).toLowerCase().replaceAll("_", " ");

function StoreSwitcher() {
  const { stores, store, storeId, setStoreId } = useConsole();
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => !wrap.current?.contains(e.target as Node) && setOpen(false);
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("click", close);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("click", close);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);

  return (
    <div className="relative" ref={wrap}>
      <button
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className="flex min-h-11 items-center gap-2.5 rounded-[10px] border border-line bg-panel py-1.5 pr-3 pl-1.5 font-bold"
      >
        <span className="rounded-[7px] bg-tag px-2 py-1 text-[13px] tracking-[.02em] text-ink">{storeId}</span>
        <span className="truncate">
          {store?.name ?? "Loading…"}
          {store && <small className="font-medium text-mute"> · {typeLabel(store.type)}</small>}
        </span>
        <ChevronIcon className="flex-none" />
      </button>
      {open && (
        <div role="menu" className="absolute top-[calc(100%+6px)] left-0 z-30 max-h-[min(420px,70vh)] w-[min(300px,calc(100vw-32px))] overflow-y-auto rounded-xl border border-line bg-panel p-1.5 shadow-[0_12px_30px_rgba(0,0,0,.14)]">
          <p className="mx-2.5 mt-1.5 mb-1 text-xs text-mute">Switch store · gold_dim_stores</p>
          {stores.map((s) => (
            <button
              key={s.id}
              role="menuitem"
              type="button"
              onClick={() => {
                setStoreId(s.id);
                setOpen(false);
              }}
              className={`flex min-h-11 w-full items-center gap-2.5 rounded-lg p-2.5 text-left hover:bg-sub ${s.id === storeId ? "bg-sub" : ""}`}
            >
              <span className="w-[54px] flex-none text-xs font-extrabold">{s.id}</span>
              <span>
                {s.name}
                <small className="block text-xs text-mute">{typeLabel(s.type)}</small>
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export function TopBar() {
  const pathname = usePathname();
  const now = useNow();
  return (
    <header className="sticky top-[60px] z-20 flex flex-wrap items-center gap-3.5 border-b border-line bg-ground/[.88] px-4 py-2.5 backdrop-blur-[8px] md:top-0 md:px-7">
      <StoreSwitcher />
      <span className="font-bold text-mute">{pageName(pathname)}</span>
      <div className="ml-auto flex items-center gap-3 text-[13px] text-mute">
        {isDemo && (
          <span className="hidden whitespace-nowrap rounded-full border border-line bg-panel px-2.5 py-[3px] sm:inline" title="NEXT_PUBLIC_USE_MOCKS=true: figures come from the local seed files">
            Demo data
          </span>
        )}
        <span className="whitespace-nowrap font-bold text-ink" suppressHydrationWarning>
          {now?.toLocaleString("en-IN", { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" })}
        </span>
      </div>
    </header>
  );
}
