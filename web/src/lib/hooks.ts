"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import useSWR, { useSWRConfig } from "swr";
import { api } from "./api";
import type { SalesPeriod, StoreId } from "./api/types";

const opts = { revalidateOnFocus: false, keepPreviousData: true };

export const useSourceInfo = () => useSWR("source", () => api.getSourceInfo(), opts);
export const useStores = () => useSWR("stores", () => api.listStores(), opts);
export const useOverview = (id: StoreId | null) =>
  useSWR(id ? ["overview", id] : null, ([, s]) => api.getOverview(s), opts);
export const useInventory = (id: StoreId | null) =>
  useSWR(id ? ["inventory", id] : null, ([, s]) => api.getInventory(s), opts);
export const useSales = (id: StoreId | null, period: SalesPeriod) =>
  useSWR(id ? ["sales", id, period] : null, ([, s, p]) => api.getSalesReport(s, p as SalesPeriod), opts);

/** Revalidate every cached query for one store (after a bill changes its sales and stock). */
export function useRefreshStore() {
  const { mutate } = useSWRConfig();
  return useCallback((id: StoreId) => mutate((key) => Array.isArray(key) && key[1] === id), [mutate]);
}

/** Size of an element, for the hand-drawn SVG charts. */
export function useSize<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setSize({ w: e.contentRect.width, h: e.contentRect.height }));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, size] as const;
}

/** Re-renders on an interval; returns null until mounted so server and client HTML match. */
export function useNow(everyMs = 15000) {
  const [now, setNow] = useState<Date | null>(null);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- start the clock after hydration
    setNow(new Date());
    const t = setInterval(() => setNow(new Date()), everyMs);
    return () => clearInterval(t);
  }, [everyMs]);
  return now;
}
