"""PricePulse analytics API: API Gateway HTTP API (payload 2.0) -> this Lambda -> Athena over pricepulse_gold.

Routes (GET only, plus OPTIONS preflight). The /stores routes are the web console's live contract
(web/src/lib/api/types.ts) and return exactly those shapes:

    GET /health                                  {"ok": true}
    GET /stores                                  Store[]
    GET /stores/{id}/overview                    Overview
    GET /stores/{id}/inventory                   InventoryReport
    GET /stores/{id}/sales?period=week|month|quarter|year
                                                 SalesReport
    GET /analytics/{name}?store_id=&date=...     one query from queries.py, raw typed rows (ops and debugging)

Every query is bound with Athena positional parameters; request values are validated and never formatted into SQL.
Config (env): ATHENA_WORKGROUP, ATHENA_DATABASE, ALLOWED_ORIGINS, CACHE_SECONDS. Region: AWS_REGION (set by Lambda).
Standard library + boto3 only.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import time
import traceback

from queries import QUERIES

QUERY_TIMEOUT_SECONDS = 25.0  # Lambda timeout is 30 s; leave room to stop the queries and answer
MAX_CACHE_ENTRIES = 256
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))  # Gold business dates (date_sk) are IST days
FULL_DAY_FROM_HOUR = 21  # same as scripts/build_seed.py: a last day that stops before 21:00 is a partial load

STORE_RE = re.compile(r"^ST\d{4}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
PERIODS = ("week", "month", "quarter", "year")
DATE_PARAMS = ("date", "compare_date", "from_date", "to_date")
TAX_RATES = (0.0, 0.05, 0.12, 0.18)
PAY = {"CASH": "Cash", "CARD": "Card", "UPI": "UPI", "WALLET": "Wallet", "GIFT_CARD": "Gift card"}
MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
DOW = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
INT_TYPES = {"tinyint", "smallint", "integer", "int", "bigint"}
FLOAT_TYPES = {"double", "float", "real", "decimal"}

# Patched in tests.
_now = time.monotonic
_sleep = time.sleep
_athena = None
_cache: dict[tuple, tuple[float, object]] = {}


class ApiError(Exception):
    def __init__(self, status: int, error: str, detail: str = ""):
        super().__init__(error)
        self.status, self.error, self.detail = status, error, detail


def athena():
    global _athena
    if _athena is None:
        import boto3

        _athena = boto3.client("athena")  # region from AWS_REGION, set by the Lambda runtime
    return _athena


def cache_seconds() -> int:
    try:
        return max(0, int(os.environ.get("CACHE_SECONDS", "3600")))
    except ValueError:
        return 3600


def cached(key: tuple, build):
    """(value, hit) from the per-container cache, building and storing it on a miss."""
    ttl, now = cache_seconds(), time.time()
    hit = _cache.get(key)
    if hit and hit[0] > now:
        return hit[1], True
    value = build()
    if ttl:
        if len(_cache) >= MAX_CACHE_ENTRIES:  # drop expired entries, or else the oldest one
            expired = [k for k, (exp, _) in _cache.items() if exp <= now]
            for k in expired or [min(_cache, key=lambda k: _cache[k][0])]:
                del _cache[k]
        _cache[key] = (now + ttl, value)
    return value, False


# ---------------------------------------------------------------- validation


def check_store(value: str | None, allow_all: bool) -> str:
    if value is None:
        raise ApiError(400, "Missing store_id")
    if STORE_RE.fullmatch(value) or (allow_all and value == "all"):
        return value
    raise ApiError(
        400, "Invalid store_id", "Expected ST followed by 4 digits, e.g. ST0007" + (', or "all"' if allow_all else "")
    )


def check_date(name: str, value: str | None) -> dt.date:
    if value is None:
        raise ApiError(400, f"Missing {name}")
    try:
        if DATE_RE.fullmatch(value):
            return dt.date.fromisoformat(value)
    except ValueError:
        pass
    raise ApiError(400, f"Invalid {name}", "Expected an ISO date, YYYY-MM-DD")


def check_period(value: str | None) -> str:
    if value not in PERIODS:
        raise ApiError(400, "Invalid period", "Expected one of: " + ", ".join(PERIODS))
    return value


def check_no_extra(qs: dict, allowed: set[str]) -> None:
    extra = sorted(set(qs) - allowed)
    if extra:
        raise ApiError(400, "Unknown query parameter", ", ".join(extra))


# ---------------------------------------------------------------- Athena


def date_sk(d: dt.date) -> int:
    return d.year * 10000 + d.month * 100 + d.day


def from_sk(sk: int) -> dt.date:
    return dt.date(sk // 10000, sk // 100 % 100, sk % 100)


def literal(name: str, value) -> str:
    """One ExecutionParameters entry. Values are validated before they get here."""
    if name == "store_id":
        if not (STORE_RE.fullmatch(value) or value == "all"):
            raise ApiError(400, "Invalid store_id")
        return f"'{value}'"
    if name in DATE_PARAMS:
        return str(date_sk(value))
    raise ApiError(500, "Query parameter has no binding", name)


def convert(value: str | None, typ: str):
    if value is None:
        return None
    typ = typ.lower()
    if typ in INT_TYPES:
        return int(value)
    if typ in FLOAT_TYPES:
        return float(value)
    if typ == "boolean":
        return value.lower() == "true"
    return value


def fetch_rows(qid: str) -> list[dict]:
    rows, token, columns, first = [], None, None, True
    while True:
        kw = {"QueryExecutionId": qid, "MaxResults": 1000}
        if token:
            kw["NextToken"] = token
        page = athena().get_query_results(**kw)
        rs = page["ResultSet"]
        if columns is None:
            columns = [(c["Name"], c["Type"]) for c in rs["ResultSetMetadata"]["ColumnInfo"]]
        data = rs.get("Rows", [])
        if first:
            data, first = data[1:], False  # the first row of the first page is the header
        for r in data:
            cells = [d.get("VarCharValue") for d in r.get("Data", [])]
            rows.append({name: convert(v, typ) for (name, typ), v in zip(columns, cells, strict=False)})
        token = page.get("NextToken")
        if not token:
            return rows


def run_queries(jobs: dict[str, tuple[str, dict]], deadline: float) -> dict[str, list[dict]]:
    """Start every job at once, poll them with backoff until done or the deadline, return rows per label."""
    workgroup = os.environ.get("ATHENA_WORKGROUP", "pricepulse")
    database = os.environ.get("ATHENA_DATABASE", "pricepulse_gold")
    started: dict[str, tuple[str, str, float]] = {}
    for label, (name, values) in jobs.items():
        q = QUERIES[name]
        kw = {
            "QueryString": q["sql"],
            "QueryExecutionContext": {"Database": database},
            "WorkGroup": workgroup,
        }
        if q["params"]:
            kw["ExecutionParameters"] = [literal(p, values[p]) for p in q["params"]]
        qid = athena().start_query_execution(**kw)["QueryExecutionId"]
        started[label] = (name, qid, _now())

    results: dict[str, list[dict]] = {}
    pending, delay = dict(started), 0.2
    while pending:
        for label, (name, qid, t0) in list(pending.items()):
            ex = athena().get_query_execution(QueryExecutionId=qid)["QueryExecution"]
            state = ex["Status"]["State"]
            if state in ("QUEUED", "RUNNING"):
                continue
            del pending[label]
            log_query(name, qid, state, t0, ex)
            if state != "SUCCEEDED":
                stop_all(pending)
                reason = ex["Status"].get("StateChangeReason") or state
                raise ApiError(500, f"Athena query {name} {state.lower()}", reason)
            results[label] = fetch_rows(qid)
        if not pending:
            break
        remaining = deadline - _now()
        if remaining <= 0:
            for name, qid, t0 in pending.values():
                log_query(name, qid, "TIMEOUT", t0)
            stop_all(pending)
            raise ApiError(504, "Query timed out", f"Athena did not finish within {QUERY_TIMEOUT_SECONDS:.0f} s")
        _sleep(min(delay, remaining))
        delay = min(delay * 1.6, 2.0)
    return results


def stop_all(pending: dict) -> None:
    for _, qid, _ in pending.values():
        try:
            athena().stop_query_execution(QueryExecutionId=qid)
        except Exception as e:  # best effort: the answer is already an error
            print(json.dumps({"event": "athena_stop_failed", "query_execution_id": qid, "error": str(e)}))


def log_query(name: str, qid: str, state: str, t0: float, ex: dict | None = None) -> None:
    stats = (ex or {}).get("Statistics", {})
    print(
        json.dumps(
            {
                "event": "athena_query",
                "name": name,
                "query_execution_id": qid,
                "state": state,
                "duration_ms": round((_now() - t0) * 1000),
                "engine_ms": stats.get("EngineExecutionTimeInMillis"),
                "scanned_bytes": stats.get("DataScannedInBytes"),
            }
        )
    )


# ---------------------------------------------------------------- shaping (web/src/lib/api/types.ts)


def money(x) -> float:
    return round(float(x or 0), 2)


def day_label(d: dt.date) -> str:
    return f"{DOW[(d.weekday() + 1) % 7]} {d.day} {MON[d.month - 1]}"


def date_label(d: dt.date) -> str:
    return f"{d.day} {MON[d.month - 1]} {d.year}"


def range_label(a: dt.date, b: dt.date) -> str:
    left = f"{a.day} {MON[a.month - 1]}" if a.year == b.year else date_label(a)
    return f"{left} – {date_label(b)}"


def month_start(d: dt.date, back: int) -> dt.date:
    n = d.year * 12 + d.month - 1 - back
    return dt.date(n // 12, n % 12 + 1, 1)


def store_shape(r: dict) -> dict:
    return {
        "id": r["store_id"],
        "name": re.sub(r"^PricePulse\s+", "", r["store_name"] or r["store_id"]),
        "city": r["city"] or "",
        "country": r["country"] or "",
        "type": r["store_type"] or "",
        "timezone": r["timezone"] or "Asia/Kolkata",
    }


def product_sales(rows: list[dict]) -> list[dict]:
    out = [
        {
            "productId": r["product_id"],
            "name": r["product_name"] or r["product_id"],
            "sku": r["sku"] or "",
            "category": r["category"] or "Uncategorised",
            "units": int(r["units"] or 0),
            "revenue": money(r["revenue"]),
        }
        for r in rows
    ]
    return sorted(out, key=lambda p: -p["revenue"])


def category_revenue(sales: list[dict]) -> list[dict]:
    totals: dict[str, float] = {}
    for s in sales:
        totals[s["category"]] = totals.get(s["category"], 0.0) + s["revenue"]
    return [{"category": c, "revenue": money(v)} for c, v in sorted(totals.items(), key=lambda kv: -kv[1])]


def stock_status(on_hand: int, reorder: int) -> str:
    return "out" if on_hand <= 0 else "low" if on_hand <= reorder else "ok"


def stock_items(rows: list[dict]) -> list[dict]:
    items = []
    for r in rows:
        on_hand, reorder = int(r["on_hand_qty"] or 0), int(r["reorder_point"] or 0)
        tax = r["tax_rate"]
        items.append(
            {
                "productId": r["product_id"],
                "sku": r["sku"] or "",
                "name": r["product_name"] or r["product_id"],
                "category": r["category"] or "Uncategorised",
                "supplier": r["supplier_name"] or "",
                "unit": r["unit"] or "",
                "price": money(r["price"]),
                "cost": None if r["unit_cost"] is None else money(r["unit_cost"]),
                "taxRate": round(tax, 2) if tax is not None and round(tax, 4) in TAX_RATES else 0.05,
                "onHand": on_hand,
                "reorderPoint": reorder,
                "status": stock_status(on_hand, reorder),
                "competitorPrice": None,  # no competitor feed in Gold yet (fact_competitor_pricing is a TODO)
            }
        )
    return items


def day_stats(row: dict | None) -> dict:
    row = row or {}
    return {
        "revenue": money(row.get("revenue")),
        "bills": int(row.get("bills") or 0),
        "units": int(row.get("units") or 0),
    }


def cumulative_by_hour(rows: list[dict], sk: int) -> list[float]:
    h = [0.0] * 24
    for r in rows:
        if r["date_sk"] == sk and r["hour"] is not None and 0 <= r["hour"] < 24:
            h[r["hour"]] += float(r["revenue"] or 0)
    for i in range(1, 24):
        h[i] += h[i - 1]
    return [money(v) for v in h]


def period_window(period: str, as_of: dt.date) -> dict:
    """Port of periodWindow() in web/src/lib/api/demo/index.ts: the current and previous windows and the buckets."""
    days = dt.timedelta
    if period == "week":
        return {
            "name": "Last 7 days",
            "a": as_of - days(6),
            "b": as_of,
            "pa": as_of - days(13),
            "pb": as_of - days(7),
            "previousLabel": "the week before",
            "bucketUnit": "day",
            "bucket": lambda s: (s.isoformat(), f"{DOW[(s.weekday() + 1) % 7]} {s.day}", day_label(s)),
        }
    if period == "month":
        a = as_of - days(29)
        return {
            "name": "Last 30 days",
            "a": a,
            "b": as_of,
            "pa": as_of - days(59),
            "pb": as_of - days(30),
            "previousLabel": "the 30 days before",
            "bucketUnit": "day",
            "bucket": lambda s: (
                s.isoformat(),
                f"{s.day} {MON[s.month - 1]}" if s == a or s.day == 1 else str(s.day),
                day_label(s),
            ),
        }
    if period == "quarter":
        a = as_of - days(90)

        def week(s: dt.date):
            i = (s - a).days // 7
            start = a + days(i * 7)
            label = f"{start.day} {MON[start.month - 1]}"
            return str(i), label, f"w/c {label}"

        return {
            "name": "Last 13 weeks",
            "a": a,
            "b": as_of,
            "pa": as_of - days(181),
            "pb": as_of - days(91),
            "previousLabel": "the 13 weeks before",
            "bucketUnit": "week",
            "bucket": week,
        }
    # year: the last 12 complete months
    ends_month = (as_of + days(1)).day == 1
    b = as_of if ends_month else month_start(as_of, 0) - days(1)
    a = month_start(b, 11)
    return {
        "name": "Last 12 months",
        "a": a,
        "b": b,
        "pa": month_start(b, 23),
        "pb": a - days(1),
        "previousLabel": "the 12 months before",
        "bucketUnit": "month",
        "bucket": lambda s: (s.isoformat()[:7], MON[s.month - 1], f"{MON[s.month - 1]} {s.year}"),
    }


# ---------------------------------------------------------------- routes


def data_as_of(deadline: float) -> tuple[dt.date, bool]:
    """The trading day the console shows as "today", and whether it is the real current IST day."""

    def build():
        rows = run_queries({"q": ("data_as_of", {})}, deadline)["q"]
        if not rows or rows[0]["date_sk"] is None:
            raise ApiError(404, "No sales data", "fact_orders_daily has no completed orders")
        return rows[0]["date_sk"], rows[0]["last_hour"]

    sk, last_hour = cached(("data_as_of",), build)[0]
    last = from_sk(sk)
    if last == dt.datetime.now(IST).date():
        return last, True
    if last_hour is not None and last_hour >= FULL_DAY_FROM_HOUR:
        return last, False
    return last - dt.timedelta(days=1), False


def load_stores(deadline: float) -> tuple[list[dict], bool]:
    return cached(("stores",), lambda: [store_shape(r) for r in run_queries({"q": ("stores", {})}, deadline)["q"]])


def active_stores(deadline: float) -> list[dict]:
    return load_stores(deadline)[0]


def require_store(store_id: str, deadline: float) -> None:
    if store_id not in {s["id"] for s in active_stores(deadline)}:
        raise ApiError(404, "Store not found", f"{store_id} is not an active store")


def overview(store_id: str, deadline: float) -> dict:
    require_store(store_id, deadline)
    date, is_today = data_as_of(deadline)
    compare = date - dt.timedelta(days=7)
    one_day = {"store_id": store_id, "date": date}
    r = run_queries(
        {
            "daily": ("sales_daily", {"store_id": store_id, "from_date": compare, "to_date": date}),
            "hourly": ("sales_hourly", {**one_day, "compare_date": compare}),
            "products": ("sales_products", {"store_id": store_id, "from_date": date, "to_date": date}),
            "inventory": ("inventory", one_day),
            "bills": ("recent_bills", one_day),
            "count": ("bill_count", one_day),
        },
        deadline,
    )
    by_day = {row["date_sk"]: row for row in r["daily"]}
    hourly_today = cumulative_by_hour(r["hourly"], date_sk(date))
    if is_today:  # the day is in progress: no points for hours that haven't happened yet
        hourly_today = hourly_today[: dt.datetime.now(IST).hour + 1]
    sales = product_sales(r["products"])
    lows = sorted(
        (s for s in stock_items(r["inventory"]) if s["status"] != "ok"),
        key=lambda s: s["onHand"] / max(1, s["reorderPoint"]),
    )
    bills_so_far = int((r["count"][0]["bills"] if r["count"] else 0) or 0)
    return {
        "storeId": store_id,
        "date": date.isoformat(),
        "compareDate": compare.isoformat(),
        "isToday": is_today,
        "today": day_stats(by_day.get(date_sk(date))),
        "compare": day_stats(by_day.get(date_sk(compare))),
        "hourly": {"today": hourly_today, "compare": cumulative_by_hour(r["hourly"], date_sk(compare))},
        "categories": category_revenue(sales),
        "topProducts": sorted(sales, key=lambda p: (-p["units"], -p["revenue"]))[:6],
        "lowStock": {"items": lows[:5], "lowCount": len(lows), "outCount": sum(s["status"] == "out" for s in lows)},
        "recentBills": [
            {
                "invoiceNo": b["order_id"],
                "time": b["local_time"],
                "items": int(b["units"] or 0),
                "payment": PAY.get(b["payment_method"] or "", b["payment_method"] or "Card"),
                "total": money(b["revenue"]),
            }
            for b in r["bills"]
        ],
        "nextInvoiceNo": f"INV-{store_id}-{bills_so_far + 1:06d}",
    }


def inventory(store_id: str, deadline: float) -> dict:
    require_store(store_id, deadline)
    date, _ = data_as_of(deadline)
    rows = run_queries({"q": ("inventory", {"store_id": store_id, "date": date})}, deadline)["q"]
    return {"storeId": store_id, "asOf": date.isoformat(), "items": stock_items(rows), "hasCompetitorFeed": False}


def sales(store_id: str, period: str, deadline: float) -> dict:
    require_store(store_id, deadline)
    as_of, _ = data_as_of(deadline)
    w = period_window(period, as_of)
    r = run_queries(
        {
            "daily": ("sales_daily", {"store_id": store_id, "from_date": w["pa"], "to_date": w["b"]}),
            "products": ("sales_products", {"store_id": store_id, "from_date": w["a"], "to_date": w["b"]}),
        },
        deadline,
    )
    a, b, pa, pb = (date_sk(w[k]) for k in ("a", "b", "pa", "pb"))
    current = day_stats(None)
    previous = day_stats(None)
    buckets: dict[str, dict] = {}
    d = w["a"]
    while d <= w["b"]:  # every bucket in the window, including empty ones
        key, label, long_label = w["bucket"](d)
        buckets.setdefault(key, {"label": label, "longLabel": long_label, "revenue": 0.0})
        d += dt.timedelta(days=1)
    for row in r["daily"]:
        sk = row["date_sk"]
        target = current if a <= sk <= b else previous if pa <= sk <= pb else None
        if target is None:
            continue
        target["revenue"] += float(row["revenue"] or 0)
        target["bills"] += int(row["bills"] or 0)
        target["units"] += int(row["units"] or 0)
        if target is current:
            buckets[w["bucket"](from_sk(sk))[0]]["revenue"] += float(row["revenue"] or 0)
    for t in (current, previous, *buckets.values()):
        t["revenue"] = money(t["revenue"])
    products = product_sales(r["products"])
    return {
        "storeId": store_id,
        "period": period,
        "name": w["name"],
        "label": range_label(w["a"], w["b"]),
        "previousLabel": w["previousLabel"],
        "bucketUnit": w["bucketUnit"],
        "current": current,
        "previous": previous,
        "buckets": list(buckets.values()),
        "products": products,
        "categories": category_revenue(products),
    }


def analytics(name: str, qs: dict, deadline: float) -> dict:
    """GET /analytics/{name}: one named query, its parameters taken from the query string by name."""
    if name not in QUERIES:
        raise ApiError(404, "Unknown analytics query", f"Known: {', '.join(sorted(QUERIES))}")
    needed = list(dict.fromkeys(QUERIES[name]["params"]))
    check_no_extra(qs, set(needed))
    values = {}
    for p in needed:
        values[p] = check_store(qs.get(p), allow_all=True) if p == "store_id" else check_date(p, qs.get(p))
    rows = run_queries({"q": (name, values)}, deadline)["q"]
    return {"name": name, "params": dict(qs), "rows": rows}


ROUTE_STORE = re.compile(r"^/stores/([^/]+)/(overview|inventory|sales)$")
ROUTE_ANALYTICS = re.compile(r"^/analytics/([^/]+)$")

# (method, path, query parameters) for docs and the build self-test
ROUTES = [
    ("GET", "/health", ""),
    ("GET", "/stores", ""),
    ("GET", "/stores/{id}/overview", ""),
    ("GET", "/stores/{id}/inventory", ""),
    ("GET", "/stores/{id}/sales", "period=week|month|quarter|year"),
    *[("GET", f"/analytics/{n}", "&".join(dict.fromkeys(q["params"]))) for n, q in QUERIES.items()],
    ("OPTIONS", "any path", "CORS preflight"),
]


def route(path: str, qs: dict, deadline: float) -> tuple[object, bool | None]:
    """(body, cache hit) for a GET; cache hit is None for uncached routes."""
    if path == "/health":
        check_no_extra(qs, set())
        return {"ok": True}, None
    if path == "/stores":
        check_no_extra(qs, set())
        return load_stores(deadline)
    m = ROUTE_STORE.fullmatch(path)
    if m:
        store_id, page = check_store(m.group(1), allow_all=False), m.group(2)
        if page == "sales":
            check_no_extra(qs, {"period"})
            period = check_period(qs.get("period"))
            return cached(("route", "sales", store_id, period), lambda: sales(store_id, period, deadline))
        check_no_extra(qs, set())
        build = overview if page == "overview" else inventory
        return cached(("route", page, store_id), lambda: build(store_id, deadline))
    m = ROUTE_ANALYTICS.fullmatch(path)
    if m:
        key = ("analytics", m.group(1), tuple(sorted(qs.items())))
        return cached(key, lambda: analytics(m.group(1), qs, deadline))
    raise ApiError(404, "Not found", f"No route for GET {path}")


# ---------------------------------------------------------------- HTTP


def cors_headers(origin: str | None) -> dict:
    allowed = [o.strip().rstrip("/") for o in os.environ.get("ALLOWED_ORIGINS", "").split(",") if o.strip()]
    h = {"Vary": "Origin"}
    if origin and (origin.rstrip("/") in allowed or "*" in allowed):
        h["Access-Control-Allow-Origin"] = origin
        h["Access-Control-Expose-Headers"] = "X-Cache"
    return h


def respond(status: int, body, origin: str | None, extra: dict | None = None) -> dict:
    headers = {"Content-Type": "application/json", **cors_headers(origin), **(extra or {})}
    return {"statusCode": status, "headers": headers, "body": json.dumps(body, separators=(",", ":"))}


def request_path(event: dict) -> str:
    path = event.get("rawPath") or "/"
    stage = event.get("requestContext", {}).get("stage")
    if stage and stage != "$default" and (path == f"/{stage}" or path.startswith(f"/{stage}/")):
        path = path[len(stage) + 1 :] or "/"
    return path.rstrip("/") or "/"


def lambda_handler(event, context):
    started = _now()
    http = event.get("requestContext", {}).get("http", {})
    method = (http.get("method") or "GET").upper()
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    origin = headers.get("origin")
    path = request_path(event)

    if method == "OPTIONS":
        preflight = {
            "Access-Control-Allow-Methods": "GET, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type, Authorization",
            "Access-Control-Max-Age": "600",
        }
        return {"statusCode": 204, "headers": {**cors_headers(origin), **preflight}, "body": ""}

    try:
        if method != "GET":
            raise ApiError(405, "Method not allowed", "The analytics API is read-only: GET and OPTIONS")
        body, hit = route(path, event.get("queryStringParameters") or {}, started + QUERY_TIMEOUT_SECONDS)
        extra = {} if hit is None else {"X-Cache": "HIT" if hit else "MISS"}
        resp = respond(200, body, origin, extra)
        status = 200
    except ApiError as e:
        resp, status = respond(e.status, {"error": e.error, "detail": e.detail}, origin), e.status
    except Exception as e:
        traceback.print_exc()
        detail = f"{type(e).__name__}: {e}"
        resp, status = respond(500, {"error": "Internal error", "detail": detail}, origin), 500
    log = {
        "event": "request",
        "method": method,
        "path": path,
        "status": status,
        "cache": resp["headers"].get("X-Cache"),
    }
    print(json.dumps({**log, "duration_ms": round((_now() - started) * 1000)}))
    return resp
