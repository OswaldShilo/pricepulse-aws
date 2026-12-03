"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { config } from "@/lib/config";
import { useStores } from "@/lib/hooks";
import type { PaymentMethod, Store } from "@/lib/api/types";

// AUTH: when Cognito is added, wrap <ConsoleProvider> in the auth provider here (see lib/auth/session.ts).

export interface CartLine {
  productId: string;
  qty: number;
}

interface ConsoleState {
  stores: Store[];
  store: Store | null;
  storeId: string;
  setStoreId: (id: string) => void;
  cart: CartLine[];
  setQty: (productId: string, qty: number) => void;
  clearCart: () => void;
  discountPct: number;
  setDiscountPct: (n: number) => void;
  payment: PaymentMethod;
  setPayment: (p: PaymentMethod) => void;
}

const Ctx = createContext<ConsoleState | null>(null);
const STORE_KEY = "pricepulse.store";

export function ConsoleProvider({ children }: { children: ReactNode }) {
  const { data: stores = [] } = useStores();
  const [storeId, setStoreIdRaw] = useState(config.defaultStoreId);
  const [cart, setCart] = useState<CartLine[]>([]);
  const [discountPct, setDiscountPct] = useState(0);
  const [payment, setPayment] = useState<PaymentMethod>("UPI");

  // Restore the last store this browser used (per-device convenience only).
  useEffect(() => {
    try {
      const saved = localStorage.getItem(STORE_KEY);
      // eslint-disable-next-line react-hooks/set-state-in-effect -- read browser storage after hydration
      if (saved) setStoreIdRaw(saved);
    } catch {}
  }, []);

  // Fall back to the default (or first) store if the saved one isn't in the list.
  useEffect(() => {
    if (stores.length && !stores.some((s) => s.id === storeId)) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- correct an unknown store id once the list loads
      setStoreIdRaw(stores.some((s) => s.id === config.defaultStoreId) ? config.defaultStoreId : stores[0].id);
    }
  }, [stores, storeId]);

  const setStoreId = useCallback((id: string) => {
    setStoreIdRaw((prev) => {
      if (prev !== id) {
        setCart([]);
        setDiscountPct(0);
      }
      return id;
    });
    try {
      localStorage.setItem(STORE_KEY, id);
    } catch {}
  }, []);

  const setQty = useCallback((productId: string, qty: number) => {
    setCart((c) => {
      if (qty <= 0) return c.filter((l) => l.productId !== productId);
      return c.some((l) => l.productId === productId)
        ? c.map((l) => (l.productId === productId ? { ...l, qty } : l))
        : [...c, { productId, qty }];
    });
  }, []);

  const clearCart = useCallback(() => {
    setCart([]);
    setDiscountPct(0);
  }, []);

  const value = useMemo<ConsoleState>(
    () => ({
      stores,
      store: stores.find((s) => s.id === storeId) ?? null,
      storeId,
      setStoreId,
      cart,
      setQty,
      clearCart,
      discountPct,
      setDiscountPct,
      payment,
      setPayment,
    }),
    [stores, storeId, setStoreId, cart, setQty, clearCart, discountPct, payment],
  );

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useConsole() {
  const v = useContext(Ctx);
  if (!v) throw new Error("useConsole must be used inside <ConsoleProvider>");
  return v;
}
