import { BillingIcon, InventoryIcon, OverviewIcon, SalesIcon } from "./icons";

export const NAV = [
  { href: "/", label: "Overview", Icon: OverviewIcon },
  { href: "/billing", label: "Billing & POS", Icon: BillingIcon },
  { href: "/inventory", label: "Inventory", Icon: InventoryIcon, badge: "low" as const },
  { href: "/sales", label: "Sales", Icon: SalesIcon },
];

export const pageName = (pathname: string) =>
  NAV.find((n) => (n.href === "/" ? pathname === "/" : pathname.startsWith(n.href)))?.label ?? "Overview";
