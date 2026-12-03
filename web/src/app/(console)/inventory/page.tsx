import type { Metadata } from "next";
import { Suspense } from "react";
import { InventoryView } from "@/components/inventory/InventoryView";
import { Skeleton } from "@/components/ui";

export const metadata: Metadata = { title: "Inventory · PricePulse" };

export default function InventoryPage() {
  // InventoryView reads ?status= from the URL
  return (
    <Suspense fallback={<Skeleton className="h-[480px]" />}>
      <InventoryView />
    </Suspense>
  );
}
