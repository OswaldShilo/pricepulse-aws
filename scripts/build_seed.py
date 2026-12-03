#!/usr/bin/env python3
"""Build the web console's demo-mode seed files (app/public/seed/) from the raw PricePulse source CSVs.

    python scripts/build_seed.py [--in datas/bronze] [--out app/public/seed] [--competitors competitor_prices.csv]
    npm run seed            (from app/; extra flags go after --, e.g. npm run seed -- --competitors ...)

Without --out it writes to public/seed/ of the package running `npm run seed`, else to app/public/seed/.

Input is the Bronze lake layout (<in>/<table>/<table>.csv) or a flat folder (<in>/<table>.csv).

The raw extracts may carry deliberate defects (bad ids, negative quantities, duplicates, mixed-case categories).
This script applies the same kind of rules the Silver layer does: rows that fail are dropped and counted in
meta.json, never patched with invented values.

Standard library only. The JSON it writes is byte-for-byte what the old Node script (build-seed.mjs) wrote,
so numbers are printed the way JavaScript prints them.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
# The console package: the one running `npm run seed`, else app/ next to this script.
APP = Path(os.environ["npm_package_json"]).parent if os.environ.get("npm_package_json") else REPO / "app"

CATEGORIES = [
    "Bakery",
    "Beverages",
    "Dairy",
    "Frozen",
    "Grocery",
    "Household",
    "Pantry",
    "Personal Care",
    "Produce",
    "Snacks",
]
TAX_RATES = [0, 0.05, 0.12, 0.18]
PAY = {"CASH": "Cash", "CARD": "Card", "UPI": "UPI", "WALLET": "Wallet", "GIFT_CARD": "Gift card"}
IST_OFFSET_MIN = 330

dropped: dict[str, int] = {}


def drop(why: str) -> None:
    dropped[why] = dropped.get(why, 0) + 1


# ---------------------------------------------------------------- JavaScript-compatible values


def js_number_str(x: float | int) -> str:
    """Number::toString from ECMAScript, which is what JSON.stringify prints."""
    if isinstance(x, bool):
        raise TypeError("bool is not a number")
    if isinstance(x, int):
        return str(x)
    if math.isnan(x) or math.isinf(x):
        return "null"
    if x == 0:
        return "0"
    sign = "-" if x < 0 else ""
    mant, _, exp = repr(abs(x)).partition("e")  # repr is the shortest round-trip form, same digits as JS
    whole, _, frac = mant.partition(".")
    digits = (whole + frac).lstrip("0")
    e10 = (int(exp) if exp else 0) - len(frac)
    stripped = digits.rstrip("0")
    e10 += len(digits) - len(stripped)
    k, n = len(stripped), len(stripped) + e10  # value = 0.<digits> x 10^n
    if k <= n <= 21:
        return sign + stripped + "0" * (n - k)
    if 0 < n <= 21:
        return sign + stripped[:n] + "." + stripped[n:]
    if -6 < n <= 0:
        return sign + "0." + "0" * (-n) + stripped
    e = n - 1
    exp_s = ("+" if e > 0 else "-") + str(abs(e))
    return sign + (stripped if k == 1 else stripped[0] + "." + stripped[1:]) + "e" + exp_s


def to_json(v: Any) -> str:
    """JSON.stringify(v) with no indentation."""
    if v is None:
        return "null"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, int | float):
        return js_number_str(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, dict):
        return "{" + ",".join(json.dumps(str(k), ensure_ascii=False) + ":" + to_json(x) for k, x in v.items()) + "}"
    if isinstance(v, list | tuple):
        return "[" + ",".join(to_json(x) for x in v) + "]"
    raise TypeError(f"cannot serialise {type(v).__name__}")


_JS_WS = " \t\n\v\f\r                 　﻿"
_DEC = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_RADIX = re.compile(r"0([xXoObB])([0-9a-fA-F]+)")


def js_number(s: str) -> float:
    """Number(s) for a string: NaN when it doesn't parse."""
    t = s.strip(_JS_WS)
    if t == "":
        return 0.0
    if _DEC.fullmatch(t):
        return float(t)
    if t in ("Infinity", "+Infinity"):
        return math.inf
    if t == "-Infinity":
        return -math.inf
    m = _RADIX.fullmatch(t)
    if m:
        try:
            return float(int(m.group(2), {"x": 16, "o": 8, "b": 2}[m.group(1).lower()]))
        except ValueError:
            pass
    return math.nan


def num(v: str | None) -> float | None:
    if v is None or v == "":
        return None
    n = js_number(v)
    return n if math.isfinite(n) else None


def to_int(v: str | None) -> int | None:
    n = num(v)
    return int(n) if n is not None and n.is_integer() else None


def round2(n: float) -> float:
    """Math.round(n * 100) / 100: halves round towards +infinity."""
    x = n * 100
    r = math.floor(x)
    if x - r >= 0.5:
        r += 1
    return r / 100


def parse_iso(iso: str) -> datetime | None:
    """Date.parse for the ISO-8601 forms in the extracts (date-only and offset-less values are taken as UTC)."""
    try:
        d = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return None
    return d.replace(tzinfo=UTC) if d.tzinfo is None else d


def to_local(iso: str, offset_min: int) -> str | None:
    """UTC ISO timestamp -> local wall-clock "YYYY-MM-DDTHH:mm" in the store's timezone (IST/GST fixed offsets)."""
    d = parse_iso(iso)
    if d is None:
        return None
    local = d.astimezone(UTC) + timedelta(minutes=offset_min)
    return local.strftime("%Y-%m-%dT%H:%M")


def offset_for(tz: str) -> int:
    return 240 if tz == "Asia/Dubai" else IST_OFFSET_MIN


# ---------------------------------------------------------------- CSV


def _split_quoted(text: str) -> list[list[str]]:
    rows, row, cell, q, i, n = [], [], [], False, 0, len(text)
    while i < n:
        c = text[i]
        if q:
            if c == '"' and i + 1 < n and text[i + 1] == '"':
                cell.append('"')
                i += 1
            elif c == '"':
                q = False
            else:
                cell.append(c)
        elif c == '"':
            q = True
        elif c == ",":
            row.append("".join(cell))
            cell = []
        elif c in "\r\n":
            if c == "\r" and i + 1 < n and text[i + 1] == "\n":
                i += 1
            row.append("".join(cell))
            rows.append(row)
            row, cell = [], []
        else:
            cell.append(c)
        i += 1
    if cell or row:
        row.append("".join(cell))
        rows.append(row)
    return rows


def read_csv(file: Path) -> list[dict[str, str]]:
    text = file.read_text(encoding="utf-8")
    if text.startswith("﻿"):
        text = text[1:]
    # Same results as the character parser; the fast path only applies when nothing is quoted.
    rows = _split_quoted(text) if '"' in text else [line.split(",") for line in re.split(r"\r\n|\r|\n", text)]
    rows = [r for r in rows if len(r) > 1 or r[0]]
    head, body = rows[0], rows[1:]
    return [{h: (r[i] if i < len(r) else "") for i, h in enumerate(head)} for r in body]


def table_file(src: Path, table: str) -> Path:
    nested = src / table / f"{table}.csv"
    return nested if nested.exists() else src / f"{table}.csv"


def rel(p: Path) -> str:
    """path.relative(app, p) with forward slashes (an absolute path when on another drive)."""
    p = Path(os.path.normpath(p))
    try:
        r = os.path.relpath(p, APP)
    except ValueError:
        r = str(p)
    r = r.replace("\\", "/")
    return "" if r == "." else r


# ---------------------------------------------------------------- build


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--in", dest="src", default=str(REPO / "datas" / "bronze"))
    ap.add_argument("--out", default=str(APP / "public" / "seed"))
    ap.add_argument("--competitors", default=None)
    args = ap.parse_args()
    src, out = Path(args.src).resolve(), Path(args.out).resolve()
    comp_candidates = [
        Path(args.competitors).resolve() if args.competitors else None,
        table_file(src, "competitor_prices"),
        src / "external/simulated_competitor_feed/competitor_prices.csv",
        src / "../external/simulated_competitor_feed/competitor_prices.csv",
    ]

    print(f"Reading {src}")

    # ---------- master data ----------
    suppliers = {}
    for s in read_csv(table_file(src, "suppliers")):
        if re.fullmatch(r"SUP\d{5}", s["supplier_id"]):
            suppliers[s["supplier_id"]] = s["supplier_name"]

    stores = []
    for s in read_csv(table_file(src, "stores")):
        if not re.fullmatch(r"ST\d{4}", s["store_id"]):
            drop("stores: bad id")
            continue
        stores.append(
            {
                "id": s["store_id"],
                "name": re.sub(r"^PricePulse\s+", "", s["store_name"]),
                "city": s["city"],
                "country": s["country"],
                "type": s["store_type"],
                "timezone": s["timezone"] or "Asia/Kolkata",
                "opened": s["opened_date"],
                "active": s["is_active"] == "true",
            }
        )
    store_by_id = {s["id"]: s for s in stores}

    products: dict[str, dict] = {}
    for p in read_csv(table_file(src, "products")):
        if p["product_id"] in products:
            drop("products: duplicate")
            continue
        price = num(p["list_price"])
        if not re.fullmatch(r"PRD\d{6}", p["product_id"]) or price is None or price <= 0:
            drop("products: bad id/price")
            continue
        wanted = p["category"].strip(_JS_WS).lower()
        category = next((c for c in CATEGORIES if c.lower() == wanted), None)
        if not category:
            drop("products: unknown category -> Uncategorised")
        cost = num(p["unit_cost"])
        if cost is None or cost < 0:
            drop("products: bad unit_cost -> null")
        tax = num(p["tax_rate"])
        products[p["product_id"]] = {
            "id": p["product_id"],
            "sku": p["sku"],
            "name": p["product_name"],
            "category": category or "Uncategorised",
            "brand": p["brand"],
            "supplierId": p["supplier_id"],
            "supplier": suppliers.get(p["supplier_id"], p["supplier_id"]),
            "cost": cost if cost is not None and cost >= 0 else None,
            "price": price,
            "taxRate": tax if tax in TAX_RATES else 0.05,
            "unit": p["unit"],
            "active": p["is_active"] == "true",
        }

    # ---------- orders ----------
    orders: dict[str, dict] = {}
    for o in read_csv(table_file(src, "orders")):
        if o["order_id"] in orders:
            drop("orders: duplicate")
            continue
        store = store_by_id.get(o["store_id"])
        if not store:
            drop("orders: unknown store")
            continue
        if o["order_status"] != "COMPLETED":
            drop(f"orders: status {o['order_status']}")
            continue
        t = to_local(o["order_timestamp"], offset_for(store["timezone"]))
        if not t:
            drop("orders: bad timestamp")
            continue
        orders[o["order_id"]] = {"id": o["order_id"], "store": o["store_id"], "t": t, "lines": [], "pay": None}

    seen_lines = set()
    for line in read_csv(table_file(src, "order_lines")):
        o = orders.get(line["order_id"])
        if not o:
            continue  # belongs to a non-completed or rejected order
        if line["order_line_id"] in seen_lines:
            drop("order_lines: duplicate")
            continue
        seen_lines.add(line["order_line_id"])
        qty, unit, amt = to_int(line["quantity"]), num(line["unit_price"]), num(line["line_amount"])
        if line["product_id"] not in products:
            drop("order_lines: unknown product")
            continue
        if qty is None or qty <= 0 or unit is None or unit <= 0 or amt is None or amt < 0:
            drop("order_lines: bad qty/price")
            continue
        o["lines"].append([line["product_id"], qty, round2(amt)])

    for p in read_csv(table_file(src, "payments")):
        o = orders.get(p["order_id"])
        if o and not o["pay"] and PAY.get(p["payment_method"]):
            o["pay"] = PAY[p["payment_method"]]

    # As-of date: the last full trading day in the extract (the final day is usually a partial load).
    max_t = max((o["t"] for o in orders.values()), default="")
    last_day = max_t[:10]
    as_of = last_day if max_t[11:] >= "21:00" else (date.fromisoformat(last_day) - timedelta(days=1)).isoformat()

    # ---------- store-level price overrides ----------
    price_overrides: dict[str, dict[str, dict]] = {}
    for c in read_csv(table_file(src, "price_changes")):
        store, price = store_by_id.get(c["store_id"]), num(c["new_price"])
        if not store or c["product_id"] not in products or price is None or price <= 0:
            drop("price_changes: invalid")
            continue
        at = to_local(c["effective_timestamp"], offset_for(store["timezone"]))
        if not at or at[:10] > as_of:
            continue
        m = price_overrides.setdefault(c["store_id"], {})
        prev = m.get(c["product_id"])
        if not prev or prev["at"] < at:
            m[c["product_id"]] = {"price": price, "at": at}

    # ---------- inventory: latest snapshot per store x product ----------
    inventory: dict[str, dict[str, dict]] = {}
    seen_snap = set()
    for s in read_csv(table_file(src, "inventory_snapshots")):
        if s["snapshot_id"] in seen_snap:
            drop("inventory: duplicate")
            continue
        seen_snap.add(s["snapshot_id"])
        on_hand, reorder = to_int(s["on_hand_qty"]), to_int(s["reorder_point"])
        reserved = to_int(s["reserved_qty"])
        reserved = 0 if reserved is None else reserved
        if s["store_id"] not in store_by_id or s["product_id"] not in products:
            drop("inventory: unknown store/product")
            continue
        if on_hand is None or on_hand < 0 or reorder is None or reorder < 0:
            drop("inventory: bad quantity")
            continue
        m = inventory.setdefault(s["store_id"], {})
        prev = m.get(s["product_id"])
        if not prev or prev["at"] < s["snapshot_timestamp"]:
            m[s["product_id"]] = {
                "onHand": on_hand,
                "reserved": reserved,
                "reorder": reorder,
                "at": s["snapshot_timestamp"],
            }

    # ---------- competitor feed (optional; simulated, not real competitor data) ----------
    competitor: dict[str, dict[str, dict]] = {}
    comp_file = next((f for f in comp_candidates if f and f.exists()), None)
    if comp_file:
        for c in read_csv(comp_file):
            price = num(c["competitor_price"])
            if c["store_id"] not in store_by_id or c["product_id"] not in products or price is None or price <= 0:
                drop("competitor: invalid")
                continue
            m = competitor.setdefault(c["store_id"], {})
            prev = m.get(c["product_id"])
            if not prev or prev["at"] < c["observed_at"]:
                m[c["product_id"]] = {"price": price, "at": c["observed_at"]}

    # ---------- write ----------
    shutil.rmtree(out, ignore_errors=True)
    (out / "stores").mkdir(parents=True)

    def write(name: str, data: Any) -> None:
        (out / name).write_text(to_json(data), encoding="utf-8", newline="")

    write("products.json", list(products.values()))
    write("stores.json", stores)

    by_store: dict[str, list[dict]] = {s["id"]: [] for s in stores}
    for o in orders.values():
        if not o["lines"]:
            drop("orders: no valid lines")
            continue
        if o["t"][:10] > as_of:
            continue  # partial day after the as-of date
        by_store[o["store"]].append(o)

    total_orders = 0
    for s in stores:
        orders_ = sorted(by_store[s["id"]], key=lambda o: o["t"])  # stable, like the JS sort
        total_orders += len(orders_)
        inv = inventory.get(s["id"], {})
        comp = competitor.get(s["id"], {})
        prices = price_overrides.get(s["id"], {})
        write(
            f"stores/{s['id']}.json",
            {
                "storeId": s["id"],
                "asOf": as_of,
                # [productId, onHand, reserved, reorderPoint, competitorPrice|null]
                "stock": [
                    [pid, r["onHand"], r["reserved"], r["reorder"], comp[pid]["price"] if pid in comp else None]
                    for pid, r in inv.items()
                    if products[pid]["active"]
                ],
                # store-specific shelf prices that differ from list price
                "prices": {pid: v["price"] for pid, v in prices.items()},
                # [orderId, localTime, payment, [[productId, qty, lineAmount], ...]]
                "orders": [[o["id"], o["t"], o["pay"] or "Card", o["lines"]] for o in orders_],
            },
        )

    meta = {
        "asOf": as_of,
        "generatedAt": datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "source": rel(src),
        "competitorFeed": rel(comp_file) if comp_file else None,
        "counts": {"stores": len(stores), "products": len(products), "orders": total_orders},
        "dropped": dropped,
    }
    write("meta.json", meta)
    print(json.dumps(meta, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
