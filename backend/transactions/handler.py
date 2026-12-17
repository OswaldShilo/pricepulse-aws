"""PricePulse transactions API: API Gateway HTTP API (payload 2.0) -> this Lambda -> DynamoDB (idempotency) + Kinesis.

Routes:

    POST /stores/{id}/bills      create a bill from the till; 201 with the receipt (duplicate: false)
    GET  /health                 {"ok": true}
    OPTIONS any path             CORS preflight

Request body (the web console's BillRequest in web/src/lib/api/types.ts, plus event_id):

    {"event_id": "<uuid>", "lines": [{"productId": "PRD001010", "qty": 2}], "discountPct": 0, "payment": "UPI",
     "customer_id": null}

event_id may instead come from an Idempotency-Key header. The till makes one per cart and reuses it on retry, so a
retried or double-clicked bill is recorded once (see "storage" below for the PENDING/COMMITTED states): a repeat of a
recorded bill gets 200 with the first bill's receipt and duplicate: true, and nothing is written to Kinesis; a repeat
while the first request is still sending gets 409 {"error": "In progress"}.

Response (201 new, 200 duplicate): the receipt the till prints, snake_case:

    {invoice_no, event_id, bill_id, store_id, created_at, business_date, payment_method, customer_id, discount_pct,
     lines: [{product_id, name, qty, unit_price, gross, discount, tax_rate, tax, line_total}],
     taxes: [{rate, taxable, tax}], items, gross_total, discount_total,
     subtotal, tax_total, total, round_off, amount_payable, duplicate}

    gross_total - discount_total == subtotal (after discounts, before GST)
    subtotal + tax_total == total, and total + round_off == amount_payable (total to the whole rupee, half-up)

Prices are never taken from the browser. Each line is repriced from the catalog snapshot the Gold job writes to
S3 (CATALOG_S3_URI, loaded once per container): the store's price if it has a price change, else the list price,
less the catalog discount and the cashier's bill discount, plus GST at the product's slab. Every money value is
rounded half-up to 2 decimals per line; bill totals are sums of the rounded lines.

Config (env): IDEMPOTENCY_TABLE, KINESIS_STREAM, CATALOG_S3_URI, ALLOWED_ORIGINS, MAX_DISCOUNT_PCT (default 50).
Region: AWS_REGION (set by Lambda). Standard library + boto3 only.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import os
import re
import time
import traceback
import uuid
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))  # business_date is the IST day (Asia/Kolkata has no DST)
STORE_RE = re.compile(r"^ST\d{4}$")
BILLS_RE = re.compile(r"^/stores/([^/]+)/bills$")
CUSTOMER_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
PAYMENTS = ("Cash", "Card", "UPI")
MAX_LINES = 200
MAX_BODY_BYTES = 64 * 1024
IDEMPOTENCY_TTL_SECONDS = 7 * 24 * 3600
LEASE_SECONDS = 60  # a PENDING claim older than this may be taken over by a retry
SCHEMA_VERSION = 1
CENT = Decimal("0.01")
RUPEE = Decimal("1")

ROUTES = [
    ("POST", "/stores/{id}/bills", "body: {event_id, lines[{productId, qty}], discountPct, payment}"),
    ("GET", "/health", ""),
    ("OPTIONS", "any path", "CORS preflight"),
]

# Patched in tests.
_now = time.monotonic
_utcnow = lambda: dt.datetime.now(dt.UTC)  # noqa: E731
_clients: dict[str, object] = {}
_catalog: dict[str, dict] | None = None


class ApiError(Exception):
    def __init__(self, status: int, error: str, detail: str = "", headers: dict | None = None):
        super().__init__(error)
        self.status, self.error, self.detail, self.headers = status, error, detail, headers or {}


def client(name: str):
    if name not in _clients:
        import boto3

        _clients[name] = boto3.client(name)  # region from AWS_REGION, set by the Lambda runtime
    return _clients[name]


def money(x) -> Decimal:
    return Decimal(str(x)).quantize(CENT, rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------- catalog


def split_s3_uri(uri: str) -> tuple[str, str]:
    m = re.match(r"^s3://([^/]+)/(.+)$", uri or "")
    if not m:
        raise RuntimeError(f"CATALOG_S3_URI must be s3://bucket/key, got {uri!r}")
    return m.group(1), m.group(2)


def catalog() -> dict[str, dict]:
    """product_id -> catalog entry, from products.json in S3. Loaded once per container."""
    global _catalog
    if _catalog is None:
        bucket, key = split_s3_uri(os.environ.get("CATALOG_S3_URI", ""))
        doc = json.loads(client("s3").get_object(Bucket=bucket, Key=key)["Body"].read())
        products = doc["products"] if isinstance(doc, dict) else doc
        _catalog = {p["product_id"]: p for p in products}
        print(json.dumps({"event": "catalog_loaded", "products": len(_catalog), "key": key}))
    return _catalog


# ---------------------------------------------------------------- validation


def parse_body(event: dict) -> dict:
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        try:
            raw = base64.b64decode(raw).decode("utf-8")
        except (ValueError, UnicodeDecodeError) as e:
            raise ApiError(400, "Invalid body", "The body is not valid base64 UTF-8") from e
    if len(raw.encode("utf-8")) > MAX_BODY_BYTES:
        raise ApiError(413, "Body too large", f"At most {MAX_BODY_BYTES // 1024} KB")
    try:
        body = json.loads(raw)
    except ValueError as e:
        raise ApiError(400, "Invalid JSON", "The body must be a JSON object") from e
    if not isinstance(body, dict):
        raise ApiError(400, "Invalid JSON", "The body must be a JSON object")
    return body


def check_store(store_id: str) -> str:
    if not STORE_RE.match(store_id):
        raise ApiError(400, "Invalid store_id", "Expected ST followed by 4 digits, e.g. ST0007")
    return store_id


def check_event_id(body: dict, headers: dict) -> str:
    from_body, from_header = body.get("event_id"), headers.get("idempotency-key")
    if from_body is not None and from_header is not None and str(from_body).lower() != str(from_header).lower():
        raise ApiError(400, "Conflicting event_id", "body.event_id and the Idempotency-Key header differ")
    value = from_body if from_body is not None else from_header
    if value is None:
        raise ApiError(400, "Missing event_id", "Send body.event_id or an Idempotency-Key header (a UUID)")
    try:
        return str(uuid.UUID(str(value)))  # canonical lower-case, hyphenated form
    except (ValueError, AttributeError) as e:
        raise ApiError(400, "Invalid event_id", "event_id must be a UUID") from e


def check_lines(lines, products: dict[str, dict]) -> list[tuple[dict, int]]:
    if not isinstance(lines, list) or not 1 <= len(lines) <= MAX_LINES:
        raise ApiError(400, "Invalid lines", f"Expected 1 to {MAX_LINES} lines")
    out = []
    for i, line in enumerate(lines):
        if not isinstance(line, dict):
            raise ApiError(400, "Invalid line", f"lines[{i}] must be an object")
        qty, pid = line.get("qty"), line.get("productId")
        if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0:
            raise ApiError(400, "Invalid quantity", f"lines[{i}].qty must be a whole number above 0")
        if not isinstance(pid, str) or pid not in products:
            raise ApiError(400, "Unknown product", f"lines[{i}].productId {pid!r} is not in the catalog")
        if not products[pid].get("active", True):
            raise ApiError(400, "Product not on sale", f"lines[{i}].productId {pid} is inactive")
        out.append((products[pid], qty))
    return out


def check_discount(value) -> Decimal:
    limit = Decimal(os.environ.get("MAX_DISCOUNT_PCT", "50"))
    try:
        pct = Decimal(str(0 if value is None else value))
    except InvalidOperation as e:
        raise ApiError(400, "Invalid discountPct", "discountPct must be a number") from e
    if isinstance(value, bool) or not pct.is_finite() or not 0 <= pct <= limit:
        raise ApiError(400, "Invalid discountPct", f"discountPct must be between 0 and {limit}")
    return pct


def check_payment(value) -> str:
    if value not in PAYMENTS:
        raise ApiError(400, "Invalid payment", "payment must be one of: " + ", ".join(PAYMENTS))
    return value


def check_customer(value) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not CUSTOMER_RE.match(value):
        raise ApiError(400, "Invalid customer_id", "customer_id must be null or 1-64 letters, digits, _ or -")
    return value


# ---------------------------------------------------------------- pricing


def price_line(product: dict, qty: int, store_id: str, bill_discount_pct: Decimal) -> dict:
    """One line, every money value rounded half-up to 2 dp. The browser's prices are never used."""
    unit_price = money((product.get("store_prices") or {}).get(store_id, product["unit_price"]))
    tax_rate = Decimal(str(product.get("gst_rate") or 0))
    keep = (1 - Decimal(str(product.get("discount") or 0))) * (1 - bill_discount_pct / 100)
    gross = unit_price * qty
    discount = money(gross * (1 - keep))
    taxable = gross - discount
    tax = money(taxable * tax_rate)
    return {
        "product_id": product["product_id"],
        "qty": qty,
        "unit_price": unit_price,
        "discount": discount,
        "tax_rate": tax_rate,
        "tax": tax,
        "line_total": money(taxable + tax),
    }


def build_bill(event_id: str, store_id: str, body: dict, products: dict[str, dict], now: dt.datetime):
    """(Kinesis event, receipt) for one request. Both come from the same repriced lines."""
    discount_pct = check_discount(body.get("discountPct"))
    payment = check_payment(body.get("payment"))
    customer_id = check_customer(body.get("customer_id"))
    picked = check_lines(body.get("lines"), products)
    lines = [price_line(p, qty, store_id, discount_pct) for p, qty in picked]
    tax_total = sum((ln["tax"] for ln in lines), Decimal("0.00"))
    total = sum((ln["line_total"] for ln in lines), Decimal("0.00"))
    amount_payable = total.quantize(RUPEE, rounding=ROUND_HALF_UP)
    business_date = now.astimezone(IST).date()
    event = {
        "schema_version": SCHEMA_VERSION,
        "event_id": event_id,
        "event_type": "bill.created",
        "store_id": store_id,
        "bill_id": f"{store_id}-{business_date:%Y%m%d}-{event_id.replace('-', '')[:10].upper()}",
        "created_at": now.astimezone(dt.UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "business_date": business_date.isoformat(),
        "payment_method": payment,
        "customer_id": customer_id,
        "lines": lines,
        "subtotal": total - tax_total,  # after discounts, before GST, so subtotal + tax_total == total
        "tax_total": tax_total,
        "total": total,
        "round_off": amount_payable - total,
        "amount_payable": amount_payable,
    }
    return event, receipt_for(event, [p for p, _ in picked], discount_pct)


def receipt_for(event: dict, products: list[dict], discount_pct: Decimal) -> dict:
    """The response body: what the till's receipt popup shows (web/src/components/billing/ReceiptModal.tsx)."""
    lines = [
        {**ln, "name": p.get("name") or ln["product_id"], "gross": ln["unit_price"] * ln["qty"]}
        for ln, p in zip(event["lines"], products, strict=True)
    ]
    slabs: dict[Decimal, dict] = {}
    for ln in lines:
        zero = Decimal("0.00")
        s = slabs.setdefault(ln["tax_rate"], {"rate": ln["tax_rate"], "taxable": zero, "tax": zero})
        s["taxable"] += ln["gross"] - ln["discount"]
        s["tax"] += ln["tax"]
    head = ("event_id", "bill_id", "store_id", "created_at", "business_date", "payment_method", "customer_id")
    tail = ("subtotal", "tax_total", "total", "round_off", "amount_payable")
    return {
        "invoice_no": event["bill_id"],
        **{k: event[k] for k in head},
        "discount_pct": discount_pct,
        "lines": lines,
        "taxes": [slabs[r] for r in sorted(slabs)],
        "items": sum(ln["qty"] for ln in lines),
        "gross_total": sum((ln["gross"] for ln in lines), Decimal("0.00")),
        "discount_total": sum((ln["discount"] for ln in lines), Decimal("0.00")),
        **{k: event[k] for k in tail},
    }


# ---------------------------------------------------------------- storage
#
# One DynamoDB item per event_id. The first request claims it as PENDING with a short lease, storing the exact event
# and receipt it is about to send; once Kinesis accepts the record it becomes COMMITTED. A request that finds:
#   COMMITTED              -> the stored receipt with duplicate: true; nothing is sent
#   PENDING, lease active  -> 409 In progress: another request is sending this bill right now
#   PENDING, lease expired -> take the lease over (conditional on it still being expired) and re-send the STORED event,
#                             so a retry never becomes a different bill, even if its cart changed
# Kinesis is at-least-once anyway: a takeover after a send whose commit was lost sends the same event twice, and the
# downstream loader keeps one row per event_id.


def _dumps(o) -> str:
    return json.dumps(o, default=_json_default, separators=(",", ":"))


def _table() -> str:
    return os.environ["IDEMPOTENCY_TABLE"]


def _key(event_id: str) -> dict:
    return {"idempotency_key": {"S": event_id}}


def _now_s() -> int:
    return int(_utcnow().timestamp())


def pending_item(event: dict, receipt: dict) -> dict:
    created = dt.datetime.fromisoformat(event["created_at"].replace("Z", "+00:00"))
    return {
        **_key(event["event_id"]),
        "status": {"S": "PENDING"},
        "lease_until": {"N": str(_now_s() + LEASE_SECONDS)},
        "store_id": {"S": event["store_id"]},
        "bill_id": {"S": event["bill_id"]},
        "total": {"N": str(event["total"])},
        "amount_payable": {"N": str(event["amount_payable"])},
        "created_at": {"S": event["created_at"]},
        "expires_at": {"N": str(int(created.timestamp()) + IDEMPOTENCY_TTL_SECONDS)},
        "event": {"S": _dumps(event)},
        "receipt": {"S": _dumps(receipt)},
    }


def in_progress(detail: str, retry_after: int) -> ApiError:
    return ApiError(409, "In progress", detail, {"Retry-After": str(max(1, retry_after))})


def claim(event: dict, receipt: dict) -> tuple[str, dict, dict]:
    """("new" | "takeover", event to send, receipt) or ("committed", {}, stored receipt). Raises 409 while another
    request holds an active lease."""
    ddb, item = client("dynamodb"), pending_item(event, receipt)
    for _ in range(2):  # a second pass only if the item expired by TTL between the put and the get
        try:
            ddb.put_item(TableName=_table(), Item=item, ConditionExpression="attribute_not_exists(idempotency_key)")
            return "new", event, receipt
        except ddb.exceptions.ConditionalCheckFailedException:
            pass
        old = ddb.get_item(TableName=_table(), Key=_key(event["event_id"]), ConsistentRead=True).get("Item")
        if old is not None:
            break
    else:
        raise in_progress("This bill changed state while it was being checked; retry", 1)

    stored = json.loads(old["receipt"]["S"])
    if old["status"]["S"] == "COMMITTED":
        return "committed", {}, stored
    now, lease_until = _now_s(), int(old["lease_until"]["N"])
    if lease_until >= now:
        raise in_progress("This bill is being recorded by another request; retry shortly", lease_until - now + 1)
    # Lease expired: take it over, keeping the stored event and receipt (the retried cart may differ).
    try:
        ddb.put_item(
            TableName=_table(),
            Item={**old, "lease_until": item["lease_until"]},
            ConditionExpression="#s = :pending AND lease_until < :now",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":pending": {"S": "PENDING"}, ":now": {"N": str(now)}},
        )
    except ddb.exceptions.ConditionalCheckFailedException as e:
        raise in_progress("Another request took this bill over; retry shortly", LEASE_SECONDS) from e
    return "takeover", json.loads(old["event"]["S"]), stored


def commit(event_id: str) -> None:
    """Mark the bill COMMITTED; the receipt stays on the item for duplicates. Best effort: the record is already in
    Kinesis, and if this fails a retry after the lease re-sends the same event (deduplicated on event_id)."""
    try:
        client("dynamodb").update_item(
            TableName=_table(),
            Key=_key(event_id),
            UpdateExpression="SET #s = :committed, committed_at = :at REMOVE lease_until, event",
            ConditionExpression="attribute_exists(idempotency_key)",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":committed": {"S": "COMMITTED"}, ":at": {"S": _utcnow().isoformat()}},
        )
    except Exception as e:
        print(json.dumps({"event": "idempotency_commit_failed", "event_id": event_id, "error": repr(e)}))


def end_lease(event_id: str) -> None:
    """After a failed send, expire our own lease so the till's retry can take over at once instead of getting 409s
    for LEASE_SECONDS. The item stays PENDING with its event. Best effort: if this fails, the lease just runs out."""
    try:
        client("dynamodb").update_item(
            TableName=_table(),
            Key=_key(event_id),
            UpdateExpression="SET lease_until = :zero",
            ConditionExpression="#s = :pending",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":zero": {"N": "0"}, ":pending": {"S": "PENDING"}},
        )
    except Exception as e:
        print(json.dumps({"event": "idempotency_end_lease_failed", "event_id": event_id, "error": repr(e)}))


def publish(event: dict) -> None:
    data = (_dumps(event) + "\n").encode("utf-8")
    client("kinesis").put_record(StreamName=os.environ["KINESIS_STREAM"], Data=data, PartitionKey=event["store_id"])


def create_bill(store_id: str, body: dict, headers: dict) -> tuple[int, dict]:
    check_store(store_id)
    event_id = check_event_id(body, headers)
    event, receipt = build_bill(event_id, store_id, body, catalog(), _utcnow())
    state, event, receipt = claim(event, receipt)
    if state == "committed":
        return 200, {**receipt, "duplicate": True}
    try:
        publish(event)
    except Exception as e:
        end_lease(event_id)
        raise ApiError(503, "Bill not recorded", "The bill stream is unavailable; retry with the same event_id") from e
    commit(event_id)
    return 201, {**receipt, "duplicate": False}


# ---------------------------------------------------------------- HTTP


def _json_default(o):
    if isinstance(o, Decimal):
        return float(o)
    raise TypeError(f"not JSON serializable: {type(o).__name__}")


def cors_headers(origin: str | None) -> dict:
    allowed = [o.strip().rstrip("/") for o in os.environ.get("ALLOWED_ORIGINS", "").split(",") if o.strip()]
    h = {"Vary": "Origin"}
    if origin and (origin.rstrip("/") in allowed or "*" in allowed):
        h["Access-Control-Allow-Origin"] = origin
        h["Access-Control-Expose-Headers"] = "Retry-After"
    return h


def respond(status: int, body, origin: str | None, extra: dict | None = None) -> dict:
    headers = {"Content-Type": "application/json", **cors_headers(origin), **(extra or {})}
    return {"statusCode": status, "headers": headers, "body": json.dumps(body, default=_json_default)}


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
            "Access-Control-Allow-Methods": "POST, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type, Authorization, Idempotency-Key",
            "Access-Control-Max-Age": "600",
        }
        return {"statusCode": 204, "headers": {**cors_headers(origin), **preflight}, "body": ""}

    log = {"event": "request", "method": method, "path": path, "event_id": None, "store_id": None}
    try:
        m = BILLS_RE.match(path)
        if path == "/health" and method == "GET":
            status, body = 200, {"ok": True}
        elif m and method == "POST":
            log["store_id"] = m.group(1)
            req = parse_body(event)
            log["event_id"] = req.get("event_id") or headers.get("idempotency-key")
            status, body = create_bill(m.group(1), req, headers)
            log["event_id"], log["duplicate"] = body["event_id"], body["duplicate"]
        elif m or path == "/health":
            raise ApiError(405, "Method not allowed", f"{method} is not supported on {path}")
        else:
            raise ApiError(404, "Not found", f"No route for {method} {path}")
        resp = respond(status, body, origin)
    except ApiError as e:
        status = e.status
        resp = respond(e.status, {"error": e.error, "detail": e.detail}, origin, e.headers)
        log["error"] = e.error
    except Exception as e:
        traceback.print_exc()
        status = 500
        resp = respond(500, {"error": "Internal error", "detail": type(e).__name__}, origin)
    if log["event_id"] is not None:
        log["event_id"] = str(log["event_id"])[:64]  # it may be unvalidated input: never log more than an id's worth
    print(json.dumps({**log, "status": status, "latency_ms": round((_now() - started) * 1000)}))
    return resp
