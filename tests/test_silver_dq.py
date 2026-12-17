from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pyspark.sql import functions as F

from pipeline.common import dq
from pipeline.common.dq import Severity, Status
from pipeline.common.report import TableStats
from pipeline.silver.checks import run_checks, table_checks

pytestmark = pytest.mark.spark  # every test here starts Spark

# WARN checks that the fixtures trip on purpose, and by how many rows
EXPECTED_WARNINGS = {
    ("orders", "store_active"): 1,  # ORD3 at inactive ST0003
    ("orders", "status_matches_payment"): 1,  # ORD4 COMPLETED + FAILED
    ("orders", "promotion_in_window"): 1,  # ORD4 in March on a June promotion
    ("order_lines", "sold_products_active"): 1,  # inactive PRD000004
    ("inventory_snapshots", "reserved_within_on_hand"): 1,
    ("returns", "return_on_refunded_order"): 2,  # RET1 (COMPLETED), RET4 (COMPLETED)
    ("returns", "return_not_in_future"): 1,  # 2099
}


def results_by_key(report):
    return {(c["table"], c["name"]): c for c in report["checks"]}


@pytest.fixture(scope="module")
def frames(spark, built):
    root, _ = built
    return {p.name: spark.read.parquet(str(p)).cache() for p in (root / "silver").iterdir() if p.name != "_rejects"}


def test_clean_fixture_lake_has_no_hard_failures(built):
    _, report = built
    hard = [c for c in report["checks"] if c["severity"] == "HARD" and c["status"] != "pass"]
    assert hard == []
    assert report["status"] == "passed"


def test_known_quirks_are_warnings_with_counts(built):
    _, report = built
    warned = {
        (c["table"], c["name"]): c["failed_rows"]
        for c in report["checks"]
        if c["severity"] == "WARN" and c["status"] == "fail"
    }
    assert warned == EXPECTED_WARNINGS
    total = results_by_key(report)[("orders", "total_is_subtotal_plus_tax")]
    assert total["status"] == "pass" and total["details"]["orders_with_shipping"] == 1
    mismatch = results_by_key(report)[("orders", "status_matches_payment")]
    assert mismatch["details"]["mismatches_by_status"] == {"COMPLETED/FAILED": 1}
    assert mismatch["sample"] == [{"order_id": "ORD000000004", "order_status": "COMPLETED", "payment_status": "FAILED"}]


def test_report_is_written(built):
    root, report = built
    reports = list((root / "_reports").glob("silver_*.json"))
    assert len(reports) == 1 and report["report_path"].endswith(reports[0].name)


def test_every_generic_and_business_check_ran(built, cfgs):
    keys = results_by_key(built[1])
    assert not [k for k, c in keys.items() if c["status"] == "skipped"]
    for t, cfg in cfgs.items():
        for name in ["rows_reconcile", f"{cfg.primary_key}_not_null", f"{cfg.primary_key}_unique"]:
            assert keys[(t, name)]["severity"] == "HARD"
    for fk in [
        ("orders", "fk_store_id_stores"),
        ("orders", "fk_customer_id_customers"),
        ("orders", "fk_promotion_id_promotions"),
        ("order_lines", "fk_order_id_orders"),
        ("order_lines", "fk_product_id_products"),
        ("payments", "fk_order_id_orders"),
        ("returns", "fk_order_id_orders"),
        ("inventory_snapshots", "fk_store_id_stores"),
        ("inventory_snapshots", "fk_product_id_products"),
        ("price_changes", "fk_product_id_products"),
        ("price_changes", "fk_store_id_stores"),
        ("products", "fk_supplier_id_suppliers"),
    ]:
        assert keys[fk]["severity"] == "HARD" and keys[fk]["status"] == "pass"


# ---------------------------------------------------------------- failure cases: break one thing, expect HARD fail


def run_for(table, frames, cfgs, stats=None):
    return {c.name: c for c in table_checks(cfgs[table], frames, cfgs, stats, datetime.now(UTC))}


def test_reconcile_fails_when_rows_go_missing(frames, cfgs):
    stats = TableStats("stores", bronze_rows=6, silver_rows=4, rejected_rows=1)
    r = run_for("stores", frames, cfgs, stats)["rows_reconcile"]
    assert r.is_hard_failure and r.details == {"actual": 5, "expected": 6, "silver_rows": 4, "rejected_rows": 1}


def test_duplicate_and_null_keys_fail(frames, cfgs):
    s = frames["stores"]
    broken = {**frames, "stores": s.unionByName(s.limit(1)).unionByName(s.limit(1).withColumn("store_id", F.lit(None)))}
    r = run_for("stores", broken, cfgs)
    assert r["store_id_unique"].is_hard_failure and r["store_id_unique"].failed_rows == 1
    assert r["store_id_not_null"].is_hard_failure


def test_orphan_foreign_key_fails_but_nullable_null_passes(frames, cfgs):
    o = frames["orders"]
    orphan = o.limit(1).withColumn("order_id", F.lit("ORD999999999")).withColumn("store_id", F.lit("ST9999"))
    r = run_for("orders", {**frames, "orders": o.unionByName(orphan)}, cfgs)
    assert r["fk_store_id_stores"].is_hard_failure and r["fk_store_id_stores"].failed_rows == 1
    assert r["fk_customer_id_customers"].status is Status.PASS  # guest order (NULL) is allowed

    no_store = o.withColumn("store_id", F.when(F.col("order_id") == "ORD000000001", None).otherwise(F.col("store_id")))
    assert run_for("orders", {**frames, "orders": no_store}, cfgs)["fk_store_id_stores"].is_hard_failure


def test_money_rules_fail_on_mismatch(frames, cfgs):
    lines = frames["order_lines"].withColumn(
        "line_amount",
        F.when(F.col("order_line_id") == "ORD000000001-L01", F.lit(99.90))
        .otherwise(F.col("line_amount"))
        .cast("decimal(12,2)"),
    )
    broken = {**frames, "order_lines": lines}
    assert run_for("order_lines", broken, cfgs)["line_amount_matches"].failed_rows == 1
    assert run_for("orders", broken, cfgs)["subtotal_matches_lines"].failed_rows == 1

    pays = frames["payments"].withColumn("amount", (F.col("amount") + F.lit(1)).cast("decimal(12,2)"))
    assert run_for("payments", {**frames, "payments": pays}, cfgs)["amount_matches_order_total"].failed_rows == 4

    rets = frames["returns"].withColumn("refund_amount", F.lit(1000).cast("decimal(12,2)"))
    assert run_for("returns", {**frames, "returns": rets}, cfgs)["refund_within_order_total"].failed_rows == 3


def test_tolerances_allow_rounding(frames, cfgs):
    lines = frames["order_lines"].withColumn("line_amount", (F.col("line_amount") + F.lit(0.02)).cast("decimal(12,2)"))
    assert run_for("order_lines", {**frames, "order_lines": lines}, cfgs)["line_amount_matches"].status is Status.PASS


def test_orders_need_lines_and_exactly_one_payment(frames, cfgs):
    lines = frames["order_lines"].where(F.col("order_id") != "ORD000000003")
    pays = frames["payments"].unionByName(frames["payments"].where(F.col("order_id") == "ORD000000001"))
    pays = pays.where(F.col("order_id") != "ORD000000002")
    r = run_for("orders", {**frames, "order_lines": lines, "payments": pays}, cfgs)
    assert r["has_lines"].failed_rows == 1 and r["has_lines"].sample[0]["order_id"] == "ORD000000003"
    assert r["exactly_one_payment"].failed_rows == 2
    assert {s["order_id"]: s["payments"] for s in r["exactly_one_payment"].sample} == {
        "ORD000000001": 2,
        "ORD000000002": 0,
    }


def test_checks_needing_missing_tables_are_skipped(frames, cfgs):
    only_orders = {"orders": frames["orders"]}
    r = run_for("orders", only_orders, cfgs)
    assert r["subtotal_matches_lines"].status is Status.SKIPPED
    assert r["fk_store_id_stores"].status is Status.SKIPPED
    assert r["order_id_unique"].status is Status.PASS


def test_dq_helpers(spark):
    child = spark.createDataFrame([("a", "p1"), ("b", None), ("c", "p9")], "id string, pid string")
    parent = spark.createDataFrame([("p1",)], "pid string")
    assert dq.foreign_key(child, "t", "pid", parent, "p", "pid", nullable=True).failed_rows == 1
    assert dq.foreign_key(child, "t", "pid", parent, "p", "pid", nullable=False).failed_rows == 2
    assert dq.unique(child, "t", ["id"]).status is Status.PASS
    warn = dq.not_null(child, "t", ["pid"], Severity.WARN)
    assert warn.is_warning and not warn.is_hard_failure


def test_run_checks_only_runs_owned_tables(frames, cfgs):
    results = run_checks(["payments"], frames, cfgs, {}, datetime.now(UTC))
    assert {r.table for r in results} == {"payments"}
