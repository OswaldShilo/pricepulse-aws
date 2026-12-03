"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { getSession } from "@/lib/auth/session";
import { useInventory, useSourceInfo } from "@/lib/hooks";
import { useConsole } from "../providers";
import { LogoIcon } from "./icons";
import { NAV } from "./nav";

export function Sidebar() {
  const pathname = usePathname();
  const { storeId } = useConsole();
  const { data: inv } = useInventory(storeId);
  const { data: source } = useSourceInfo();
  const low = inv?.items.filter((i) => i.status !== "ok").length ?? 0;
  const me = getSession();

  return (
    <aside className="sticky top-0 z-[25] flex flex-row items-center gap-2 overflow-x-auto bg-side px-3 py-2 text-[#eaf3ee] md:h-screen md:flex-col md:items-stretch md:gap-0 md:overflow-visible md:px-3.5 md:py-[18px]">
      <div className="flex items-center gap-2.5 pr-2 text-lg font-extrabold tracking-[-0.01em] md:px-2 md:pt-1 md:pb-[22px]">
        <i className="grid size-8 flex-none place-items-center rounded-[9px] bg-tag text-ink">
          <LogoIcon width={18} height={18} />
        </i>
        <span className="hidden md:inline">PricePulse</span>
      </div>

      <nav className="flex flex-row gap-1 md:flex-col">
        {NAV.map(({ href, label, Icon, badge }) => {
          const on = href === "/" ? pathname === "/" : pathname.startsWith(href);
          return (
            <Link
              key={href}
              href={href}
              aria-current={on ? "page" : undefined}
              title={label}
              className={`flex min-h-11 items-center gap-3 whitespace-nowrap rounded-[10px] px-3 py-2 font-semibold md:py-[11px] ${
                on ? "bg-tag text-ink" : "text-side-ink hover:bg-white/[.07] hover:text-white"
              }`}
            >
              <Icon width={20} height={20} className="flex-none" />
              <span className="hidden sm:inline">{label}</span>
              {badge && low > 0 && (
                <em className={`ml-auto rounded-full px-2 text-xs font-bold not-italic ${on ? "bg-ink text-tag" : "bg-tag text-ink"}`}>
                  {low}
                </em>
              )}
            </Link>
          );
        })}
      </nav>

      <div className="mt-auto hidden border-t border-white/[.12] px-2 pt-3.5 text-[13px] text-side-mute md:block">
        <div>
          <span className="mr-1.5 inline-block size-2 rounded-full bg-[#4ade80]" />
          {source?.freshness ?? "Loading…"}
        </div>
        <div className="mt-1">Source: {source?.source ?? "…"}</div>
        {/* AUTH: replace with the signed-in Cognito user and a sign-out menu. */}
        <div className="mt-3.5 flex items-center gap-2.5 font-semibold text-white">
          <b className="grid size-[34px] place-items-center rounded-full bg-white/[.14] text-[13px]">{me.initials}</b>
          <div>
            {me.name}
            <small className="block font-medium text-side-mute">{me.signedIn ? "Signed in" : "No sign-in yet"}</small>
          </div>
        </div>
      </div>
    </aside>
  );
}
