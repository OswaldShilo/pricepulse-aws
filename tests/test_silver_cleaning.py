from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from pipeline.silver.transform import DUPLICATE_REASON, MALFORMED_REASON

pytestmark = pytest.mark.spark  # every test here starts Spark


def by(rows: list[dict], key: str) -> dict:
    return {r[key]: r for r in rows}


def reasons(rows: list[dict], key: str) -> dict:
    return {r[key]: r["reject_reason"] for r in rows}


def test_strings_are_trimmed_and_empty_becomes_null(silver):
    sup = by(silver("suppliers"), "supplier_id")
    assert sup["SUP00005"]["supplier_name"] == "Supplier 005"
    assert by(silver("stores"), "store_id")["ST0002"]["city"] is None
    assert by(silver("customers"), "customer_id")["CUS0000002"]["email"] is None
    assert by(silver("orders"), "order_id")["ORD000000002"]["customer_id"] is None  # guest


def test_booleans_parse_and_active_is_renamed(silver):
    sup = by(silver("suppliers"), "supplier_id")
    assert "active" not in sup["SUP00001"]
    assert sup["SUP00001"]["is_active"] is True
    assert sup["SUP00005"]["is_active"] is False  # "FALSE" after trim, any case


def test_numbers_cast_to_declared_types(silver):
    p = by(silver("products"), "product_id")["PRD000002"]
    assert p["unit_cost"] == Decimal("60.00") and p["list_price"] == Decimal("105.00")
    assert p["tax_rate"] == Decimal("0.1800")
    o = by(silver("orders"), "order_id")["ORD000000002"]
    assert o["shipping_amount"] == Decimal("40.00")
    assert by(silver("order_lines"), "order_line_id")["ORD000000001-L01"]["quantity"] == 2


def test_timestamps_are_utc_and_ist_date_is_derived(silver):
    o = by(silver("orders"), "order_id")
    # 20:00 UTC is already the next day in India
    assert o["ORD000000001"]["order_timestamp"] == datetime(2025, 1, 10, 20, 0)
    assert o["ORD000000001"]["order_date_ist"] == date(2025, 1, 11)
    # +05:30 offset is converted to UTC; the IST date stays the local date
    assert o["ORD000000004"]["order_timestamp"] == datetime(2025, 2, 28, 19, 30)
    assert o["ORD000000004"]["order_date_ist"] == date(2025, 3, 1)
    assert o["ORD000000002"]["order_timestamp"] == datetime(2025, 2, 1, 6, 15, 0, 500000)
    assert by(silver("payments"), "payment_id")["PAY000000001"]["payment_timestamp"] == datetime(2025, 1, 10, 20, 0)


def test_audit_columns(silver):
    for r in silver("orders"):
        assert r["_run_id"] == "test-run"
        assert r["_source_file"].endswith("bronze/orders/orders.csv")
        assert isinstance(r["_ingested_at"], datetime)


def test_unparseable_rows_are_rejected_with_a_reason(silver):
    assert reasons(silver("_rejects/suppliers"), "supplier_id") == {
        "SUPX": r"supplier_id: does not match ^SUP\d{5}$",
        "SUP00006": "lead_time_days: not an integer",
    }
    assert reasons(silver("_rejects/stores"), "store_id") == {"ST0005": "opened_date: not a yyyy-MM-dd date"}
    assert reasons(silver("_rejects/products"), "product_id") == {
        "PRD000006": "unit_cost: not a DECIMAL(12,2)",
        "PRD000007": "created_at: not an ISO-8601 timestamp with offset",  # no offset: rejected, not guessed
    }
    assert reasons(silver("_rejects/promotions"), "promotion_id") == {"PROMO00003": "discount_value: not an integer"}
    assert reasons(silver("_rejects/payments"), "payment_id") == {"PAY000000005": "amount: not a DECIMAL(12,2)"}
    assert reasons(silver("_rejects/returns"), "return_id") == {
        "RET000000010": "return_timestamp: not an ISO-8601 timestamp with offset"
    }
    assert reasons(silver("_rejects/price_changes"), "price_change_id") == {
        "PC_000000000003": "new_price: not a DECIMAL(12,2)"
    }
    inv = reasons(silver("_rejects/inventory_snapshots"), "snapshot_id")
    assert inv == {
        "INV_000000000005": "on_hand_qty: not an integer",
        "inv_bad": r"snapshot_id: does not match ^INV_[0-9A-F]{12}$",
    }


def test_orders_rejects(silver):
    rej = silver("_rejects/orders")
    got = sorted((r["order_id"], r["reject_reason"], r["subtotal"], r["order_timestamp"]) for r in rej)
    assert got == [
        ("ORD000000001", DUPLICATE_REASON, "200.00", "2025-01-10T20:00:00.000000+00:00"),
        ("ORD000000005", "subtotal: not a DECIMAL(12,2)", "12,50", "2025-03-02T10:00:00+00:00"),
        ("ORD000000006", "order_timestamp: not an ISO-8601 timestamp with offset", "10.00", "yesterday"),
    ]


def test_missing_key_and_malformed_rows(silver):
    rej = silver("_rejects/customers")
    assert sorted(r["reject_reason"] for r in rej) == sorted(
        [
            "customer_id: missing primary key",
            MALFORMED_REASON,
        ]
    )
    malformed = next(r for r in rej if r["reject_reason"] == MALFORMED_REASON)
    assert malformed["raw_record"] == "CUS0000005,RETAIL"


def test_one_row_can_carry_several_reasons(silver):
    lines = reasons(silver("_rejects/order_lines"), "order_line_id")
    assert lines["ORD000000004-L02"] == "quantity: not an integer"
    assert lines["ORD000000004-LX"] == (
        r"order_line_id: does not match ^ORD\d{9}-L\d{2}$; unit_price: not a DECIMAL(12,2)"
    )


def test_business_rows_are_kept(silver):
    orders = by(silver("orders"), "order_id")
    assert orders["ORD000000002"]["order_status"] == "CANCELLED"
    assert orders["ORD000000003"]["order_status"] == "REFUNDED"
    assert by(silver("products"), "product_id")["PRD000004"]["is_active"] is False
    assert by(silver("stores"), "store_id")["ST0003"]["is_active"] is False
    assert {r["payment_status"] for r in silver("payments")} >= {"FAILED", "REFUNDED"}
