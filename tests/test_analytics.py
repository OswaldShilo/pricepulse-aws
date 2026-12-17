"""Analytics Lambda (backend/analytics): routing, validation, Athena polling, shaping, cache, CORS. No network:
Athena is a fake client that answers by query name."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend" / "analytics"))

import handler  # noqa: E402
from queries import QUERIES  # noqa: E402

ORIGIN = "https://console.example.com"
DAYS = {"from_date": "2026-11-01", "to_date": "2026-11-02"}
SQL_TO_NAME = {q["sql"]: name for name, q in QUERIES.items()}

# name -> (columns [(name, athena type)], rows)
RESULTS = {
    "stores": (
        [("store_id", "varchar"), ("store_name", "varchar"), ("city", "varchar"), ("country", "varchar"),
         ("store_type", "varchar"), ("timezone", "varchar")],
        [("ST0007", "PricePulse Chennai 07", "Chennai", "IN", "SUPERMARKET", "Asia/Kolkata")],
    ),
    "data_as_of": ([("date_sk", "integer"), ("last_hour", "integer")], [("20261102", "22")]),
    "sales_daily": (
        [("date_sk", "integer"), ("revenue", "decimal"), ("bills", "bigint"), ("units", "bigint")],
        [("20261026", "900.50", "3", "7"), ("20261031", "100.00", "1", "1"), ("20261102", "1234.567", "5", "12")],
    ),
    "sales_hourly": (
        [("date_sk", "integer"), ("hour", "integer"), ("revenue", "decimal")],
        [("20261026", "9", "900.50"), ("20261102", "10", "1000.00"), ("20261102", "18", "234.567")],
    ),
    "sales_products": (
        [("product_id", "varchar"), ("product_name", "varchar"), ("sku", "varchar"), ("category", "varchar"),
         ("units", "bigint"), ("revenue", "decimal")],
        [("PRD000001", "Rice 5kg", "SKU1", "Staples", "2", "800.00"),
         ("PRD000002", "Milk 1L", "SKU2", "Dairy", "9", "400.00"),
         ("PRD000003", None, None, None, "1", "34.57")],
    ),
    "recent_bills": (
        [("order_id", "varchar"), ("local_time", "varchar"), ("payment_method", "varchar"), ("units", "bigint"),
         ("revenue", "decimal")],
        [("ORD000000010", "2026-11-02T20:41", "UPI", "3", "250.00"),
         ("ORD000000009", "2026-11-02T19:05", None, "1", "40.00")],
    ),
    "bill_count": ([("bills", "bigint")], [("41",)]),
    "inventory": (
        [("store_id", "varchar"), ("product_id", "varchar"), ("sku", "varchar"), ("product_name", "varchar"),
         ("category", "varchar"), ("supplier_name", "varchar"), ("unit", "varchar"), ("price", "decimal"),
         ("unit_cost", "decimal"), ("tax_rate", "decimal"), ("on_hand_qty", "integer"), ("reorder_point", "integer")],
        [("ST0007", "PRD000001", "SKU1", "Rice 5kg", "Staples", "Acme", "bag", "410.00", "300.00", "0.05", "50", "10"),
         ("ST0007", "PRD000002", "SKU2", "Milk 1L", "Dairy", "Acme", "each", "45.00", None, "0.00", "4", "10"),
         ("ST0007", "PRD000003", "SKU3", "Soap", "Home", None, "each", "30.00", "20.00", "0.07", "0", "5")],
    ),
}  # fmt: skip


class FakeAthena:
    """Answers start/get/results/stop like Athena. `states` is the sequence get_query_execution walks through."""

    def __init__(self, states=("RUNNING", "SUCCEEDED"), reason=None, page_size=2):
        self.states, self.reason, self.page_size = list(states), reason, page_size
        self.started: list[dict] = []
        self.stopped: list[str] = []
        self.polls: dict[str, int] = {}
        self.names: dict[str, str] = {}

    def start_query_execution(self, **kw):
        assert "ResultConfiguration" not in kw, "the workgroup sets the output location"
        qid = f"qid-{len(self.started) + 1}"
        self.started.append(kw)
        self.names[qid] = SQL_TO_NAME[kw["QueryString"]]
        return {"QueryExecutionId": qid}

    def get_query_execution(self, QueryExecutionId):
        n = self.polls.get(QueryExecutionId, 0)
        self.polls[QueryExecutionId] = n + 1
        state = self.states[min(n, len(self.states) - 1)]
        status = {"State": state}
        if self.reason and state == "FAILED":
            status["StateChangeReason"] = self.reason
        return {"QueryExecution": {"Status": status, "Statistics": {"DataScannedInBytes": 123}}}

    def get_query_results(self, QueryExecutionId, MaxResults, NextToken=None):
        cols, rows = RESULTS[self.names[QueryExecutionId]]
        header = {"Data": [{"VarCharValue": c} for c, _ in cols]}
        body = [{"Data": [{} if v is None else {"VarCharValue": v} for v in r]} for r in rows]
        allrows = [header, *body]
        start = int(NextToken or 0)
        page = {
            "ResultSet": {
                "Rows": allrows[start : start + self.page_size],
                "ResultSetMetadata": {"ColumnInfo": [{"Name": c, "Type": t} for c, t in cols]},
            }
        }
        if start + self.page_size < len(allrows):
            page["NextToken"] = str(start + self.page_size)
        return page

    def stop_query_execution(self, QueryExecutionId):
        self.stopped.append(QueryExecutionId)


@pytest.fixture
def athena(monkeypatch):
    fake = FakeAthena()
    clock = {"t": 1000.0}
    monkeypatch.setattr(handler, "_athena", fake)
    monkeypatch.setattr(handler, "_now", lambda: clock["t"])
    monkeypatch.setattr(handler, "_sleep", lambda s: clock.__setitem__("t", clock["t"] + s))
    monkeypatch.setattr(handler, "_cache", {})
    monkeypatch.setenv("ALLOWED_ORIGINS", f"http://localhost:3000, {ORIGIN}")
    monkeypatch.setenv("ATHENA_WORKGROUP", "pricepulse")
    monkeypatch.setenv("ATHENA_DATABASE", "pricepulse_gold")
    monkeypatch.delenv("CACHE_SECONDS", raising=False)
    return fake


def call(path, method="GET", qs=None, origin=ORIGIN, stage="$default"):
    event = {
        "version": "2.0",
        "rawPath": path,
        "queryStringParameters": qs,
        "headers": {"origin": origin} if origin else {},
        "requestContext": {"http": {"method": method, "path": path}, "stage": stage},
    }
    resp = handler.lambda_handler(event, None)
    return resp, (json.loads(resp["body"]) if resp["body"] else None)


def test_overview_matches_the_web_contract(athena):
    resp, body = call("/stores/ST0007/overview")
    assert resp["statusCode"] == 200, body
    assert resp["headers"]["X-Cache"] == "MISS"
    assert resp["headers"]["Access-Control-Allow-Origin"] == ORIGIN
    assert set(body) == {
        "storeId", "date", "compareDate", "isToday", "today", "compare", "hourly", "categories", "topProducts",
        "lowStock", "recentBills", "nextInvoiceNo",
    }  # fmt: skip
    assert body["date"] == "2026-11-02" and body["compareDate"] == "2026-10-26" and body["isToday"] is False
    assert body["today"] == {"revenue": 1234.57, "bills": 5, "units": 12}
    assert body["compare"] == {"revenue": 900.5, "bills": 3, "units": 7}
    assert isinstance(body["today"]["bills"], int) and isinstance(body["today"]["revenue"], float)
    today, compare = body["hourly"]["today"], body["hourly"]["compare"]
    assert len(today) == 24 and today[9] == 0 and today[10] == 1000.0 and today[23] == 1234.57
    assert compare[8] == 0 and compare[9] == 900.5
    assert body["topProducts"][0]["productId"] == "PRD000002"  # most units first
    assert body["topProducts"][2]["category"] == "Uncategorised" and body["topProducts"][2]["name"] == "PRD000003"
    assert body["categories"][0] == {"category": "Staples", "revenue": 800.0}
    assert body["lowStock"]["lowCount"] == 2 and body["lowStock"]["outCount"] == 1
    assert [i["status"] for i in body["lowStock"]["items"]] == ["out", "low"]
    assert body["recentBills"][0] == {
        "invoiceNo": "ORD000000010", "time": "2026-11-02T20:41", "items": 3, "payment": "UPI", "total": 250.0,
    }  # fmt: skip
    assert body["recentBills"][1]["payment"] == "Card"  # no payment row: same default as the demo seed
    assert body["nextInvoiceNo"] == "INV-ST0007-000042"

    # Every query: right database and workgroup, bound parameters only, no output location.
    for kw in athena.started:
        assert kw["QueryExecutionContext"] == {"Database": "pricepulse_gold"} and kw["WorkGroup"] == "pricepulse"
        assert "ST0007" not in kw["QueryString"] and "2026" not in kw["QueryString"]
    daily = next(kw for i, kw in enumerate(athena.started, 1) if athena.names[f"qid-{i}"] == "sales_daily")
    assert daily["ExecutionParameters"] == ["'ST0007'", "'ST0007'", "20261026", "20261102"]


def test_inventory_shape_types_and_pagination(athena):
    resp, body = call("/stores/ST0007/inventory")
    assert resp["statusCode"] == 200
    assert set(body) == {"storeId", "asOf", "items", "hasCompetitorFeed"}
    assert body["asOf"] == "2026-11-02" and body["hasCompetitorFeed"] is False
    assert len(body["items"]) == 3  # 4 result rows over 2 pages (page size 2, header included)
    rice, milk, soap = body["items"]
    assert rice == {
        "productId": "PRD000001", "sku": "SKU1", "name": "Rice 5kg", "category": "Staples", "supplier": "Acme",
        "unit": "bag", "price": 410.0, "cost": 300.0, "taxRate": 0.05, "onHand": 50, "reorderPoint": 10,
        "status": "ok", "competitorPrice": None,
    }  # fmt: skip
    assert milk["cost"] is None and milk["status"] == "low" and milk["taxRate"] == 0.0
    assert soap["status"] == "out" and soap["taxRate"] == 0.05 and soap["supplier"] == ""  # 0.07 isn't a GST slab


def test_sales_report_week(athena):
    resp, body = call("/stores/ST0007/sales", qs={"period": "week"})
    assert resp["statusCode"] == 200
    assert body["name"] == "Last 7 days" and body["label"] == "27 Oct – 2 Nov 2026" and body["bucketUnit"] == "day"
    assert body["current"] == {"revenue": 1334.57, "bills": 6, "units": 13}
    assert body["previous"] == {"revenue": 900.5, "bills": 3, "units": 7}
    assert [b["label"] for b in body["buckets"]] == ["Tue 27", "Wed 28", "Thu 29", "Fri 30", "Sat 31", "Sun 1", "Mon 2"]
    assert body["buckets"][-1] == {"label": "Mon 2", "longLabel": "Mon 2 Nov", "revenue": 1234.57}
    assert body["buckets"][0]["revenue"] == 0.0
    assert body["products"][0]["productId"] == "PRD000001"  # by revenue
    assert {c["category"] for c in body["categories"]} == {"Staples", "Dairy", "Uncategorised"}


def test_period_windows_match_the_demo_adapter():
    as_of = handler.dt.date(2026, 11, 2)
    year = handler.period_window("year", as_of)
    assert (year["a"].isoformat(), year["b"].isoformat()) == ("2025-11-01", "2026-10-31")
    assert (year["pa"].isoformat(), year["pb"].isoformat()) == ("2024-11-01", "2025-10-31")
    quarter = handler.period_window("quarter", as_of)
    assert quarter["bucket"](quarter["a"]) == ("0", "4 Aug", "w/c 4 Aug")
    month = handler.period_window("month", as_of)
    assert month["bucket"](month["a"])[1] == "4 Oct" and month["bucket"](handler.dt.date(2026, 11, 1))[1] == "1 Nov"


def test_stores_list(athena):
    resp, body = call("/stores")
    assert resp["statusCode"] == 200
    assert body == [
        {"id": "ST0007", "name": "Chennai 07", "city": "Chennai", "country": "IN", "type": "SUPERMARKET",
         "timezone": "Asia/Kolkata"}
    ]  # fmt: skip


def test_analytics_route_returns_typed_rows(athena):
    resp, body = call(
        "/analytics/sales_daily", qs={"store_id": "all", "from_date": "2026-10-01", "to_date": "2026-11-02"}
    )
    assert resp["statusCode"] == 200
    assert body["rows"][0] == {"date_sk": 20261026, "revenue": 900.5, "bills": 3, "units": 7}
    assert athena.started[0]["ExecutionParameters"] == ["'all'", "'all'", "20261001", "20261102"]


@pytest.mark.parametrize(
    "path, qs",
    [
        ("/stores/ST7/overview", None),
        ("/stores/all/overview", None),  # "all" only on /analytics
        ("/stores/ST0007%27%20OR%20%271%27%3D%271/inventory", None),
        ("/stores/ST0007/sales", {"period": "decade"}),
        ("/stores/ST0007/sales", None),
        ("/stores/ST0007/inventory", {"store_id": "ST0001"}),
        ("/analytics/sales_daily", {"store_id": "ST0007", "from_date": "2026-13-01", "to_date": "2026-11-02"}),
        ("/analytics/sales_daily", {"store_id": "ST0007", "from_date": "02/11/2026", "to_date": "2026-11-02"}),
        ("/analytics/sales_daily", {**DAYS, "store_id": "ST0007' OR '1'='1"}),
        ("/analytics/sales_daily", {**DAYS, "store_id": "ST0007", "from_date": "2026-11-01; DROP TABLE x"}),
        ("/analytics/recent_bills", {"store_id": "ST0007"}),  # missing date
        ("/analytics/stores", {"limit": "1"}),
    ],
)  # fmt: skip
def test_bad_input_is_400_and_never_reaches_athena(athena, path, qs):
    resp, body = call(path, qs=qs)
    assert resp["statusCode"] == 400, body
    assert set(body) == {"error", "detail"} and body["error"]
    assert athena.started == []


@pytest.mark.parametrize("path", ["/analytics/drop_tables", "/nope", "/stores/ST0007/payments"])
def test_unknown_route_or_name_is_404(athena, path):
    resp, body = call(path)
    assert resp["statusCode"] == 404 and body["error"]
    assert athena.started == []


def test_unknown_store_is_404(athena):
    resp, body = call("/stores/ST0099/overview")
    assert resp["statusCode"] == 404 and "ST0099" in body["detail"]


def test_running_past_the_limit_stops_the_query_and_returns_504(athena):
    athena.states = ["RUNNING"]
    resp, body = call("/stores")
    assert resp["statusCode"] == 504 and body["error"] == "Query timed out"
    assert athena.stopped == ["qid-1"]
    assert handler._now() - 1000.0 >= handler.QUERY_TIMEOUT_SECONDS
    assert athena.polls["qid-1"] < 40  # backoff, not a tight loop


def test_failed_query_returns_500_with_the_reason(athena):
    athena.states, athena.reason = ["FAILED"], "TABLE_NOT_FOUND: Table pricepulse_gold.dim_stores does not exist"
    resp, body = call("/stores")
    assert resp["statusCode"] == 500
    assert "failed" in body["error"] and "TABLE_NOT_FOUND" in body["detail"]


def test_second_identical_call_is_a_cache_hit(athena):
    first, body1 = call("/stores/ST0007/sales", qs={"period": "month"})
    n = len(athena.started)
    second, body2 = call("/stores/ST0007/sales", qs={"period": "month"})
    assert first["headers"]["X-Cache"] == "MISS" and second["headers"]["X-Cache"] == "HIT"
    assert body1 == body2 and len(athena.started) == n
    third, _ = call("/stores/ST0007/sales", qs={"period": "year"})  # different params: a miss
    assert third["headers"]["X-Cache"] == "MISS" and len(athena.started) > n


def test_cache_can_be_switched_off(athena, monkeypatch):
    monkeypatch.setenv("CACHE_SECONDS", "0")
    call("/stores")
    resp, _ = call("/stores")
    assert resp["headers"]["X-Cache"] == "MISS" and len(athena.started) == 2


def test_options_preflight_returns_cors_headers(athena):
    resp, _ = call("/stores/ST0007/overview", method="OPTIONS", origin="http://localhost:3000")
    h = resp["headers"]
    assert resp["statusCode"] == 204
    assert h["Access-Control-Allow-Origin"] == "http://localhost:3000"
    assert h["Access-Control-Allow-Methods"] == "GET, OPTIONS"
    assert "Content-Type" in h["Access-Control-Allow-Headers"] and "Authorization" in h["Access-Control-Allow-Headers"]
    assert athena.started == []
    other, _ = call("/stores", method="OPTIONS", origin="https://evil.example")
    assert "Access-Control-Allow-Origin" not in other["headers"]


def test_health_stage_prefix_and_methods(athena):
    resp, body = call("/prod/health", stage="prod")
    assert resp["statusCode"] == 200 and body == {"ok": True} and "X-Cache" not in resp["headers"]
    resp, body = call("/stores/ST0007/bills", method="POST")
    assert resp["statusCode"] == 405 and body["error"] == "Method not allowed"
