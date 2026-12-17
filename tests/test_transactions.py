"""Transactions Lambda (backend/transactions): validation, repricing, receipt, PENDING/COMMITTED idempotency, Kinesis.

No network: DynamoDB, Kinesis and S3 are real boto3 clients behind botocore Stubbers, so any AWS call a test did not
expect fails it (that is how "no Kinesis write on a duplicate" is checked). Also covers the Gold catalog snapshot.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import io
import json
import re
from decimal import Decimal
from pathlib import Path

import boto3
import pytest
from botocore.response import StreamingBody
from botocore.stub import ANY, Stubber

# Loaded under its own name: test_analytics.py imports backend/analytics/handler.py as `handler`.
_SPEC = importlib.util.spec_from_file_location(
    "transactions_handler", Path(__file__).resolve().parents[1] / "backend" / "transactions" / "handler.py"
)
handler = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(handler)

ORIGIN = "http://localhost:3000"
EVENT_ID = "6f1c2a9e-3b4d-4e5f-8a7b-9c0d1e2f3a4b"
NOW = dt.datetime(2026, 12, 16, 20, 15, 30, 123000, tzinfo=dt.UTC)  # 01:45 on the 17th in IST
TABLE, STREAM = "pricepulse-idempotency", "pricepulse-bills"
CATALOG_URI = "s3://pricepulse-065948378116-ap-south-1-an/serving/catalog/products.json"
CATALOG = {
    "schema_version": 1,
    "products": [
        {"product_id": "PRD000001", "name": "Rice 5kg", "unit_price": 410.0, "discount": 0.0, "gst_rate": 0.05,
         "active": True, "store_prices": {"ST0007": 399.0}},
        {"product_id": "PRD000002", "name": "Milk 1L", "unit_price": 10.10, "discount": 0.0, "gst_rate": 0.05,
         "active": True},
        {"product_id": "PRD000003", "name": "Soap", "unit_price": 100.0, "discount": 0.10, "gst_rate": 0.18,
         "active": True},
        {"product_id": "PRD000004", "name": "Old stock", "unit_price": 5.0, "discount": 0.0, "gst_rate": 0.0,
         "active": False},
        {"product_id": "PRD000005", "name": "Bread", "unit_price": 12.50, "discount": 0.0, "gst_rate": 0.0,
         "active": True},
    ],
}  # fmt: skip


class Capture:
    """Stubber param matcher that accepts anything and remembers it."""

    def __eq__(self, other):
        self.value = other
        return True


@pytest.fixture
def aws(monkeypatch):
    monkeypatch.setenv("IDEMPOTENCY_TABLE", TABLE)
    monkeypatch.setenv("KINESIS_STREAM", STREAM)
    monkeypatch.setenv("CATALOG_S3_URI", CATALOG_URI)
    monkeypatch.setenv("ALLOWED_ORIGINS", ORIGIN)
    kw = {"region_name": "ap-south-1", "aws_access_key_id": "test", "aws_secret_access_key": "test"}
    clients = {name: boto3.client(name, **kw) for name in ("dynamodb", "kinesis", "s3")}
    stubs = {name: Stubber(c) for name, c in clients.items()}
    for s in stubs.values():
        s.activate()
    monkeypatch.setattr(handler, "_clients", clients)
    monkeypatch.setattr(handler, "_catalog", {p["product_id"]: p for p in CATALOG["products"]})
    monkeypatch.setattr(handler, "_utcnow", lambda: NOW)
    yield stubs
    for s in stubs.values():
        s.assert_no_pending_responses()
        s.deactivate()


def post(body: dict | str, store="ST0007", headers=None):
    event = {
        "rawPath": f"/stores/{store}/bills",
        "requestContext": {"http": {"method": "POST"}, "stage": "$default"},
        "headers": {"origin": ORIGIN, "content-type": "application/json", **(headers or {})},
        "body": body if isinstance(body, str) else json.dumps(body),
        "isBase64Encoded": False,
    }
    r = handler.lambda_handler(event, None)
    return r["statusCode"], json.loads(r["body"]) if r["body"] else None, r["headers"]


def bill(**over):
    return {"event_id": EVENT_ID, "lines": [{"productId": "PRD000002", "qty": 2}], "discountPct": 0,
            "payment": "UPI", **over}  # fmt: skip


def expect_claim(stubs, item: Capture | None = None):
    stubs["dynamodb"].add_response(
        "put_item",
        {},
        {"TableName": TABLE, "Item": item or ANY, "ConditionExpression": "attribute_not_exists(idempotency_key)"},
    )


def expect_commit(stubs):
    stubs["dynamodb"].add_response(
        "update_item",
        {},
        {
            "TableName": TABLE,
            "Key": {"idempotency_key": {"S": EVENT_ID}},
            "UpdateExpression": "SET #s = :committed, committed_at = :at REMOVE lease_until, event",
            "ConditionExpression": "attribute_exists(idempotency_key)",
            "ExpressionAttributeNames": {"#s": "status"},
            "ExpressionAttributeValues": {":committed": {"S": "COMMITTED"}, ":at": ANY},
        },
    )


def expect_publish(stubs, data: Capture | None = None, commit: bool = True):
    """A successful put_record, then (by default) the COMMITTED update that always follows it."""
    stubs["kinesis"].add_response(
        "put_record",
        {"ShardId": "shardId-000000000000", "SequenceNumber": "1"},
        {"StreamName": STREAM, "Data": data or ANY, "PartitionKey": "ST0007"},
    )
    if commit:
        expect_commit(stubs)


def expect_taken(stubs, stored: dict):
    """put_item finds the event_id taken; the consistent read returns `stored`."""
    stubs["dynamodb"].add_client_error(
        "put_item", service_error_code="ConditionalCheckFailedException", http_status_code=400
    )
    stubs["dynamodb"].add_response(
        "get_item",
        {"Item": stored},
        {"TableName": TABLE, "Key": {"idempotency_key": {"S": EVENT_ID}}, "ConsistentRead": True},
    )


def published(data: Capture) -> dict:
    raw = data.value.decode("utf-8")
    assert raw.endswith("\n") and raw.count("\n") == 1
    return json.loads(raw)


STORED_EVENT = {"schema_version": 1, "event_id": EVENT_ID, "store_id": "ST0007", "bill_id": "ST0007-20261217-OLD",
                "lines": [{"product_id": "PRD000003", "qty": 1}], "total": 99.0}  # fmt: skip
STORED_RECEIPT = {"invoice_no": "ST0007-20261217-OLD", "event_id": EVENT_ID, "bill_id": "ST0007-20261217-OLD",
                  "store_id": "ST0007", "total": 99.0, "amount_payable": 99.0, "round_off": 0.0}  # fmt: skip


def stored_item(status: str, lease_until: int | None = None) -> dict:
    item = {
        "idempotency_key": {"S": EVENT_ID},
        "status": {"S": status},
        "store_id": {"S": "ST0007"},
        "bill_id": {"S": "ST0007-20261217-OLD"},
        "total": {"N": "99"},
        "created_at": {"S": "2026-12-16T20:10:00.000Z"},
        "expires_at": {"N": "1"},
        "receipt": {"S": json.dumps(STORED_RECEIPT)},
    }
    if status == "PENDING":
        item |= {"lease_until": {"N": str(lease_until)}, "event": {"S": json.dumps(STORED_EVENT)}}
    return item


NOW_S = int(NOW.timestamp())


END_LEASE_PARAMS = {
    "TableName": TABLE,
    "Key": {"idempotency_key": {"S": EVENT_ID}},
    "UpdateExpression": "SET lease_until = :zero",
    "ConditionExpression": "#s = :pending",
    "ExpressionAttributeNames": {"#s": "status"},
    "ExpressionAttributeValues": {":zero": {"N": "0"}, ":pending": {"S": "PENDING"}},
}


def takeover_params(old: dict) -> dict:
    return {
        "TableName": TABLE,
        "Item": {**old, "lease_until": {"N": str(NOW_S + 60)}},
        "ConditionExpression": "#s = :pending AND lease_until < :now",
        "ExpressionAttributeNames": {"#s": "status"},
        "ExpressionAttributeValues": {":pending": {"S": "PENDING"}, ":now": {"N": str(NOW_S)}},
    }


# ---------------------------------------------------------------- happy path


def test_valid_bill_is_claimed_published_committed_and_answered_201_with_receipt(aws):
    item, data = Capture(), Capture()
    expect_claim(aws, item)
    expect_publish(aws, data)

    status, body, headers = post(bill())

    assert status == 201
    assert headers["Access-Control-Allow-Origin"] == ORIGIN
    line = {"product_id": "PRD000002", "qty": 2, "unit_price": 10.1, "discount": 0.0, "tax_rate": 0.05, "tax": 1.01,
            "line_total": 21.21}  # fmt: skip
    assert body == {
        "invoice_no": "ST0007-20261217-6F1C2A9E3B",
        "event_id": EVENT_ID,
        "bill_id": "ST0007-20261217-6F1C2A9E3B",
        "store_id": "ST0007",
        "created_at": "2026-12-16T20:15:30.123Z",
        "business_date": "2026-12-17",
        "payment_method": "UPI",
        "customer_id": None,
        "discount_pct": 0.0,
        "lines": [{**line, "name": "Milk 1L", "gross": 20.2}],
        "taxes": [{"rate": 0.05, "taxable": 20.2, "tax": 1.01}],
        "items": 2,
        "gross_total": 20.2,
        "discount_total": 0.0,
        "subtotal": 20.2,
        "tax_total": 1.01,
        "total": 21.21,
        "round_off": -0.21,
        "amount_payable": 21.0,
        "duplicate": False,
    }

    ev = published(data)
    assert ev == {
        "schema_version": 1,
        "event_id": EVENT_ID,
        "event_type": "bill.created",
        "store_id": "ST0007",
        "bill_id": "ST0007-20261217-6F1C2A9E3B",
        "created_at": "2026-12-16T20:15:30.123Z",
        "business_date": "2026-12-17",  # IST day, not the UTC day
        "payment_method": "UPI",
        "customer_id": None,
        "lines": [line],
        "subtotal": 20.2,
        "tax_total": 1.01,
        "total": 21.21,
        "round_off": -0.21,
        "amount_payable": 21.0,
    }

    it = item.value
    assert it["idempotency_key"] == {"S": EVENT_ID}
    assert it["status"] == {"S": "PENDING"}
    assert int(it["lease_until"]["N"]) == NOW_S + 60
    assert it["store_id"] == {"S": "ST0007"} and it["total"] == {"N": "21.21"}
    assert it["amount_payable"] == {"N": "21"}
    assert it["created_at"] == {"S": "2026-12-16T20:15:30.123Z"}
    assert int(it["expires_at"]["N"]) == NOW_S + 7 * 24 * 3600
    assert json.loads(it["event"]["S"]) == ev  # exactly what a takeover would re-send
    assert json.loads(it["receipt"]["S"]) == {k: v for k, v in body.items() if k != "duplicate"}


def test_idempotency_key_header_is_accepted_and_normalised(aws):
    data = Capture()
    expect_claim(aws)
    expect_publish(aws, data)
    b = bill()
    del b["event_id"]
    status, body, _ = post(b, headers={"Idempotency-Key": EVENT_ID.upper()})
    assert status == 201 and body["event_id"] == EVENT_ID
    assert published(data)["event_id"] == EVENT_ID


# ---------------------------------------------------------------- idempotency states


def test_committed_duplicate_returns_stored_receipt_without_writing_to_kinesis(aws):
    expect_taken(aws, stored_item("COMMITTED"))
    # No Kinesis response is queued: a put_record call would fail the request and this test.

    status, body, _ = post(bill(lines=[{"productId": "PRD000001", "qty": 9}]))  # different cart, same event_id

    assert status == 200
    assert body == {**STORED_RECEIPT, "duplicate": True}


def test_pending_with_active_lease_is_409_in_progress(aws):
    expect_taken(aws, stored_item("PENDING", lease_until=NOW_S + 25))

    status, body, headers = post(bill())

    assert status == 409
    assert body["error"] == "In progress" and body["detail"]
    assert headers["Retry-After"] == "26"


def test_pending_with_expired_lease_is_taken_over_and_resends_the_stored_event(aws):
    old = stored_item("PENDING", lease_until=NOW_S - 1)
    expect_taken(aws, old)
    aws["dynamodb"].add_response("put_item", {}, takeover_params(old))
    data = Capture()
    expect_publish(aws, data)

    status, body, _ = post(bill())  # this cart is Milk x2; the stored bill is Soap x1

    assert status == 201
    assert published(data) == STORED_EVENT  # the original bill, not the retried cart
    assert body == {**STORED_RECEIPT, "duplicate": False}


def test_takeover_lost_to_another_request_is_409(aws):
    expect_taken(aws, stored_item("PENDING", lease_until=NOW_S - 1))
    aws["dynamodb"].add_client_error(
        "put_item", service_error_code="ConditionalCheckFailedException", http_status_code=400
    )
    status, body, headers = post(bill())
    assert (status, body["error"]) == (409, "In progress")
    assert headers["Retry-After"] == "60"


def test_kinesis_failure_ends_the_lease_and_returns_503_without_deleting(aws):
    expect_claim(aws)
    aws["kinesis"].add_client_error(
        "put_record", service_error_code="ProvisionedThroughputExceededException", http_status_code=400
    )
    aws["dynamodb"].add_response("update_item", {}, END_LEASE_PARAMS)
    # No delete_item is queued: the old rollback would fail this test.

    status, body, _ = post(bill())

    assert status == 503
    assert body["error"] == "Bill not recorded" and "retry" in body["detail"]


def test_retry_after_kinesis_failure_takes_over_and_goes_through(aws):
    item = Capture()
    expect_claim(aws, item)
    aws["kinesis"].add_client_error("put_record", service_error_code="ResourceNotFoundException", http_status_code=400)
    aws["dynamodb"].add_response("update_item", {}, END_LEASE_PARAMS)
    assert post(bill())[0] == 503

    pending = {**item.value, "lease_until": {"N": "0"}}  # what end_lease left behind
    expect_taken(aws, pending)
    aws["dynamodb"].add_response("put_item", {}, takeover_params(pending))
    data = Capture()
    expect_publish(aws, data)
    status, body, _ = post(bill())
    assert status == 201 and body["duplicate"] is False
    assert published(data) == json.loads(pending["event"]["S"])


def test_commit_failure_still_answers_201(aws, capsys):
    expect_claim(aws)
    expect_publish(aws, commit=False)
    aws["dynamodb"].add_client_error("update_item", service_error_code="InternalServerError", http_status_code=400)
    status, body, _ = post(bill())
    assert status == 201 and body["amount_payable"] == 21.0
    assert "idempotency_commit_failed" in capsys.readouterr().out


# ---------------------------------------------------------------- pricing


def test_repricing_ignores_browser_prices_and_totals(aws):
    data = Capture()
    expect_claim(aws)
    expect_publish(aws, data)
    b = bill(
        lines=[{"productId": "PRD000002", "qty": 2, "unitPrice": 0.01, "price": 0.01, "amount": 0.02}],
        total=0.02,
        subtotal=0.02,
        tax=0,
    )
    status, body, _ = post(b)
    assert status == 201 and body["total"] == 21.21 and body["lines"][0]["unit_price"] == 10.1
    line = published(data)["lines"][0]
    assert (line["unit_price"], line["line_total"]) == (10.1, 21.21)


def test_store_price_and_catalog_discount_and_bill_discount(aws):
    data = Capture()
    expect_claim(aws)
    expect_publish(aws, data)
    b = bill(lines=[{"productId": "PRD000001", "qty": 1}, {"productId": "PRD000003", "qty": 3}], discountPct=10)
    assert post(b)[0] == 201
    rice, soap = published(data)["lines"]
    # Rice: ST0007's store price 399.00, not list 410.00. 10% bill discount -> 39.90 off, 359.10 taxable, 5% GST.
    assert rice == {"product_id": "PRD000001", "qty": 1, "unit_price": 399.0, "discount": 39.9, "tax_rate": 0.05,
                    "tax": 17.96, "line_total": 377.06}  # fmt: skip
    # Soap: 3 x 100.00 = 300.00; catalog 10% then bill 10% -> keep 81% -> 57.00 off, 243.00 taxable, 18% GST.
    assert soap == {"product_id": "PRD000003", "qty": 3, "unit_price": 100.0, "discount": 57.0, "tax_rate": 0.18,
                    "tax": 43.74, "line_total": 286.74}  # fmt: skip


def test_gst_rounds_half_up_per_line_then_sums(aws):
    data = Capture()
    expect_claim(aws)
    expect_publish(aws, data)
    # 10.10 at 5% GST is 0.505: half-up per line gives 0.51 (float round() and banker's rounding give 0.50).
    # Two such lines sum to 1.02; rounding the bill's GST once (1.01) would be off by a paisa.
    b = bill(lines=[{"productId": "PRD000002", "qty": 1}, {"productId": "PRD000002", "qty": 1}])
    status, body, _ = post(b)
    ev = published(data)
    assert [ln["tax"] for ln in ev["lines"]] == [0.51, 0.51]
    assert [ln["line_total"] for ln in ev["lines"]] == [10.61, 10.61]
    assert (ev["subtotal"], ev["tax_total"], ev["total"], body["total"]) == (20.2, 1.02, 21.22, 21.22)


@pytest.mark.parametrize(
    "lines, total, payable, round_off",
    [
        ([{"productId": "PRD000005", "qty": 1}], 12.5, 13.0, 0.5),  # exactly .50 rounds UP (banker's would give 12)
        ([{"productId": "PRD000005", "qty": 3}], 37.5, 38.0, 0.5),
        ([{"productId": "PRD000002", "qty": 1}], 10.61, 11.0, 0.39),
        ([{"productId": "PRD000002", "qty": 2}], 21.21, 21.0, -0.21),
        ([{"productId": "PRD000005", "qty": 2}], 25.0, 25.0, 0.0),
    ],
)
def test_amount_payable_is_total_rounded_half_up_to_whole_rupees(aws, lines, total, payable, round_off):
    data = Capture()
    expect_claim(aws)
    expect_publish(aws, data)
    status, body, _ = post(bill(lines=lines))
    ev = published(data)
    assert status == 201
    for doc in (ev, body):
        assert (doc["total"], doc["amount_payable"], doc["round_off"]) == (total, payable, round_off)
    assert ev["schema_version"] == 1


def test_receipt_groups_tax_by_rate_and_reconciles(aws):
    expect_claim(aws)
    expect_publish(aws)
    lines = [{"productId": "PRD000003", "qty": 3}, {"productId": "PRD000005", "qty": 1},
             {"productId": "PRD000001", "qty": 1}, {"productId": "PRD000002", "qty": 2}]  # fmt: skip
    status, r, _ = post(bill(lines=lines, discountPct=10))
    assert status == 201
    assert [ln["name"] for ln in r["lines"]] == ["Soap", "Bread", "Rice 5kg", "Milk 1L"]
    assert r["discount_pct"] == 10.0 and r["items"] == 7
    assert r["taxes"] == [
        {"rate": 0.0, "taxable": 11.25, "tax": 0.0},
        {"rate": 0.05, "taxable": 377.28, "tax": 18.87},  # Rice 359.10 (17.96) + Milk 18.18 (0.91)
        {"rate": 0.18, "taxable": 243.0, "tax": 43.74},
    ]
    cents = lambda x: round(x * 100)  # noqa: E731
    assert cents(r["gross_total"]) - cents(r["discount_total"]) == cents(r["subtotal"])
    assert cents(r["subtotal"]) + cents(r["tax_total"]) == cents(r["total"])
    assert cents(r["total"]) + cents(r["round_off"]) == cents(r["amount_payable"])
    assert sum(cents(t["tax"]) for t in r["taxes"]) == cents(r["tax_total"])


def test_price_line_uses_decimal_half_up():
    p = {"product_id": "X", "unit_price": 0.35, "gst_rate": 0.05}
    line = handler.price_line(p, 3, "ST0001", Decimal(0))  # 1.05 taxable, 0.0525 GST -> 0.05
    assert (line["tax"], line["line_total"]) == (Decimal("0.05"), Decimal("1.10"))
    line = handler.price_line({**p, "unit_price": 0.25}, 1, "ST0001", Decimal("50"))  # 0.125 off -> 0.13 (half-up)
    assert line["discount"] == Decimal("0.13")


# ---------------------------------------------------------------- validation (no AWS calls)


@pytest.mark.parametrize(
    "store, body, error",
    [
        ("NOPE", bill(), "Invalid store_id"),
        ("ST007", bill(), "Invalid store_id"),
        ("ST0007", bill(event_id="not-a-uuid"), "Invalid event_id"),
        ("ST0007", {k: v for k, v in bill().items() if k != "event_id"}, "Missing event_id"),
        ("ST0007", bill(lines=[]), "Invalid lines"),
        ("ST0007", bill(lines=[{"productId": "PRD000002", "qty": 1}] * 201), "Invalid lines"),
        ("ST0007", bill(lines=[{"productId": "PRD000002", "qty": 0}]), "Invalid quantity"),
        ("ST0007", bill(lines=[{"productId": "PRD000002", "qty": 1.5}]), "Invalid quantity"),
        ("ST0007", bill(lines=[{"productId": "PRD000002", "qty": True}]), "Invalid quantity"),
        ("ST0007", bill(lines=[{"productId": "PRD999999", "qty": 1}]), "Unknown product"),
        ("ST0007", bill(lines=[{"productId": "PRD000004", "qty": 1}]), "Product not on sale"),
        ("ST0007", bill(discountPct=51), "Invalid discountPct"),
        ("ST0007", bill(discountPct="NaN"), "Invalid discountPct"),
        ("ST0007", bill(payment="Bitcoin"), "Invalid payment"),
        ("ST0007", bill(customer_id="a b"), "Invalid customer_id"),
        ("ST0007", "{not json", "Invalid JSON"),
        ("ST0007", "[1, 2]", "Invalid JSON"),
    ],
)
def test_bad_requests_are_400_with_error_shape_and_touch_nothing(aws, store, body, error):
    status, resp, _ = post(body, store=store)
    assert status == 400
    assert resp["error"] == error and resp["detail"]
    assert set(resp) == {"error", "detail"}


def test_conflicting_event_ids_are_rejected(aws):
    status, resp, _ = post(bill(), headers={"Idempotency-Key": "11111111-2222-4333-8444-555555555555"})
    assert (status, resp["error"]) == (400, "Conflicting event_id")


def test_oversized_body_is_413(aws):
    status, resp, _ = post(bill(pad="x" * 70_000))
    assert (status, resp["error"]) == (413, "Body too large")


# ---------------------------------------------------------------- HTTP and catalog


def test_preflight_and_unlisted_origin(aws):
    preflight = {
        "rawPath": "/stores/ST0007/bills",
        "requestContext": {"http": {"method": "OPTIONS"}},
        "headers": {"origin": ORIGIN},
    }
    r = handler.lambda_handler(preflight, None)
    assert r["statusCode"] == 204
    assert r["headers"]["Access-Control-Allow-Origin"] == ORIGIN
    assert "POST" in r["headers"]["Access-Control-Allow-Methods"]
    assert "Idempotency-Key" in r["headers"]["Access-Control-Allow-Headers"]
    _, _, headers = post(bill(event_id="bad"), headers={"origin": "https://evil.example"})
    assert "Access-Control-Allow-Origin" not in headers


def test_unknown_route_and_wrong_method(aws):
    r = handler.lambda_handler({"rawPath": "/stores", "requestContext": {"http": {"method": "GET"}}}, None)
    assert r["statusCode"] == 404
    r = handler.lambda_handler({"rawPath": "/stores/ST0007/bills", "requestContext": {"http": {"method": "GET"}}}, None)
    assert r["statusCode"] == 405


def test_logs_are_structured_and_never_contain_the_body(aws, capsys):
    expect_claim(aws)
    expect_publish(aws)
    post(bill(customer_id="CUST_SECRET_42"))
    logs = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    req = [x for x in logs if x["event"] == "request"][-1]
    assert req["event_id"] == EVENT_ID and req["store_id"] == "ST0007" and req["status"] == 201
    assert isinstance(req["latency_ms"], int)
    assert "CUST_SECRET_42" not in json.dumps(logs) and "PRD000002" not in json.dumps(logs)


def test_catalog_is_loaded_from_s3_once_per_container(aws, monkeypatch):
    monkeypatch.setattr(handler, "_catalog", None)
    raw = json.dumps(CATALOG).encode()
    aws["s3"].add_response(
        "get_object",
        {"Body": StreamingBody(io.BytesIO(raw), len(raw))},
        {"Bucket": "pricepulse-065948378116-ap-south-1-an", "Key": "serving/catalog/products.json"},
    )
    for _ in range(2):  # one S3 response queued: a second load would fail
        expect_claim(aws)
        expect_publish(aws)
        assert post(bill())[0] == 201


# ---------------------------------------------------------------- Gold catalog snapshot


@pytest.mark.spark
def test_build_catalog_from_gold(spark):
    from pyspark.sql import Row

    from pipeline.gold.catalog import build_catalog

    products = spark.createDataFrame([
        Row(product_sk=-1, product_id="UNKNOWN", product_name="Unknown", list_price=None, tax_rate=None,
            is_active=None),
        Row(product_sk=1, product_id="PRD000001", product_name="Rice", list_price=Decimal("410.00"),
            tax_rate=Decimal("0.0500"), is_active=True),
        Row(product_sk=2, product_id="PRD000002", product_name="Milk", list_price=Decimal("45.00"),
            tax_rate=Decimal("0.0000"), is_active=False),
        Row(product_sk=3, product_id="PRD000003", product_name="Bad rate", list_price=Decimal("30.00"),
            tax_rate=Decimal("0.0700"), is_active=True),
    ])  # fmt: skip
    stores = spark.createDataFrame([Row(store_sk=7, store_id="ST0007"), Row(store_sk=8, store_id="ST0008")])
    changes = spark.createDataFrame([
        Row(store_sk=7, product_sk=1, new_price=Decimal("400.00"), effective_timestamp=dt.datetime(2026, 10, 1)),
        Row(store_sk=7, product_sk=1, new_price=Decimal("399.00"), effective_timestamp=dt.datetime(2026, 11, 1)),
        Row(store_sk=8, product_sk=1, new_price=Decimal("405.50"), effective_timestamp=dt.datetime(2026, 9, 1)),
    ])  # fmt: skip

    doc = build_catalog(products, changes, stores)

    assert doc["schema_version"] == 1 and doc["generated_at"].endswith("Z")
    assert doc["products"] == [
        {"product_id": "PRD000001", "name": "Rice", "unit_price": 410.0, "discount": 0.0, "gst_rate": 0.05,
         "active": True, "store_prices": {"ST0007": 399.0, "ST0008": 405.5}},
        {"product_id": "PRD000002", "name": "Milk", "unit_price": 45.0, "discount": 0.0, "gst_rate": 0.0,
         "active": False},
    ]  # fmt: skip


def test_response_has_every_field_the_web_live_adapter_reads(aws):
    """Contract with web/src/lib/api/live/index.ts: each BillResponse field (and line field) must be in the body."""
    src = (Path(__file__).resolve().parents[1] / "web" / "src" / "lib" / "api" / "live" / "index.ts").read_text("utf-8")
    block = re.search(r"interface BillResponse \{(.*?)\n\}", src, re.S).group(1)
    top = set(re.findall(r"^  (\w+):", block, re.M))
    line_fields = set(re.findall(r"(\w+):", re.search(r"lines: \{(.*?)\}\[\]", block).group(1)))
    assert {"invoice_no", "amount_payable", "round_off", "lines", "duplicate"} <= top  # the parse found the interface

    expect_claim(aws)
    expect_publish(aws)
    _, body, _ = post(bill())
    assert top <= set(body), top - set(body)
    assert line_fields <= set(body["lines"][0]), line_fields - set(body["lines"][0])
