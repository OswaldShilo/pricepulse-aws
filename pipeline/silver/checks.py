"""Silver data-quality checks.

HARD checks fail the run. WARN checks describe known quirks of the synthetic source data: they are counted in
the report, never fixed or dropped here (Silver cleans; Gold decides).

Generic checks (row reconciliation, PK, foreign keys) come from tables.yaml. Business-rule checks are registered
below with @check and say which Silver tables they need; if one is missing (e.g. `--table orders` before
order_lines was ever built) the check is reported as skipped.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pyspark.sql import DataFrame
from pyspark.sql import functions as F

from ..common import dq
from ..common.dq import CheckResult, Severity
from ..common.report import TableStats
from .config import TableConfig

HARD, WARN = Severity.HARD, Severity.WARN

LINE_TOLERANCE = 0.02
SUBTOTAL_TOLERANCE = 0.05
# order_status -> payment_status values that are consistent with it
EXPECTED_PAYMENT = {"COMPLETED": ["CAPTURED"], "REFUNDED": ["REFUNDED"], "CANCELLED": ["FAILED", "REFUNDED"]}

Frames = dict[str, DataFrame]
CheckFn = Callable[[Frames, datetime], "DataFrame | tuple[DataFrame, dict[str, Any]]"]


@dataclass(frozen=True)
class Check:
    table: str
    name: str
    severity: Severity
    description: str
    needs: tuple[str, ...]
    fn: CheckFn
    sample: tuple[str, ...] = ()


REGISTRY: list[Check] = []


def check(table: str, name: str, severity: Severity, description: str, needs: tuple[str, ...] = (), sample=()):
    def deco(fn: CheckFn) -> CheckFn:
        REGISTRY.append(Check(table, name, severity, description, (table, *needs), fn, tuple(sample)))
        return fn

    return deco


def _group_counts(df: DataFrame, *cols: str) -> dict[str, int]:
    return {"/".join(str(r[c]) for c in cols): r["count"] for r in df.groupBy(*cols).count().orderBy(*cols).collect()}


# ---------------------------------------------------------------- HARD: money and order completeness


@check(
    "order_lines",
    "line_amount_matches",
    HARD,
    f"line_amount = quantity x unit_price - discount_amount (+/-{LINE_TOLERANCE})",
    sample=("order_line_id", "quantity", "unit_price", "discount_amount", "line_amount"),
)
def _line_amount(f: Frames, now: datetime):
    diff = F.abs(F.col("quantity") * F.col("unit_price") - F.col("discount_amount") - F.col("line_amount"))
    return f["order_lines"].where(diff > LINE_TOLERANCE)


@check(
    "orders",
    "subtotal_matches_lines",
    HARD,
    f"orders.subtotal = sum(order_lines.line_amount) (+/-{SUBTOTAL_TOLERANCE})",
    needs=("order_lines",),
    sample=("order_id", "subtotal", "lines_total"),
)
def _subtotal(f: Frames, now: datetime):
    sums = f["order_lines"].groupBy("order_id").agg(F.sum("line_amount").alias("lines_total"))
    return (
        f["orders"].join(sums, "order_id").where(F.abs(F.col("subtotal") - F.col("lines_total")) > SUBTOTAL_TOLERANCE)
    )


@check(
    "orders",
    "has_lines",
    HARD,
    "every order has at least one order line",
    needs=("order_lines",),
    sample=("order_id", "order_status"),
)
def _has_lines(f: Frames, now: datetime):
    return f["orders"].join(f["order_lines"].select("order_id").distinct(), "order_id", "left_anti")


@check(
    "orders",
    "exactly_one_payment",
    HARD,
    "every order has exactly one payment",
    needs=("payments",),
    sample=("order_id", "payments"),
)
def _one_payment(f: Frames, now: datetime):
    n = f["payments"].groupBy("order_id").agg(F.count(F.lit(1)).alias("payments"))
    return (
        f["orders"]
        .select("order_id")
        .join(n, "order_id", "left")
        .withColumn("payments", F.coalesce("payments", F.lit(0)))
        .where(F.col("payments") != 1)
    )


@check(
    "payments",
    "amount_matches_order_total",
    HARD,
    "payments.amount = orders.total_amount",
    needs=("orders",),
    sample=("payment_id", "order_id", "amount", "total_amount"),
)
def _payment_amount(f: Frames, now: datetime):
    o = f["orders"].select("order_id", "total_amount")
    return f["payments"].join(o, "order_id").where(~F.col("amount").eqNullSafe(F.col("total_amount")))


@check(
    "returns",
    "refund_within_order_total",
    HARD,
    "returns.refund_amount <= orders.total_amount",
    needs=("orders",),
    sample=("return_id", "order_id", "refund_amount", "total_amount"),
)
def _refund(f: Frames, now: datetime):
    o = f["orders"].select("order_id", "total_amount")
    return f["returns"].join(o, "order_id").where(F.col("refund_amount") > F.col("total_amount"))


# ---------------------------------------------------------------- WARN: known source quirks


@check(
    "orders",
    "total_is_subtotal_plus_tax",
    WARN,
    "total_amount = subtotal + tax_amount (shipping is not part of total_amount)",
    sample=("order_id", "subtotal", "tax_amount", "shipping_amount", "total_amount"),
)
def _total(f: Frames, now: datetime):
    o = f["orders"]
    shipped = o.where(F.col("shipping_amount") > 0).count()
    details = {
        "orders_with_shipping": shipped,
        "info": f"{shipped:,} orders have shipping_amount > 0, which total_amount leaves out "
        "(Gold adds billed_total_incl_shipping)",
    }
    return o.where(F.col("total_amount") != F.col("subtotal") + F.col("tax_amount")), details


@check(
    "orders",
    "status_matches_payment",
    WARN,
    "order_status agrees with payment_status (COMPLETED~CAPTURED, REFUNDED~REFUNDED, CANCELLED~FAILED/REFUNDED)",
    needs=("payments",),
    sample=("order_id", "order_status", "payment_status"),
)
def _status(f: Frames, now: datetime):
    ok = F.lit(False)
    for status, pays in EXPECTED_PAYMENT.items():
        ok = ok | ((F.col("order_status") == status) & F.col("payment_status").isin(pays))
    joined = (
        f["orders"]
        .select("order_id", "order_status")
        .join(f["payments"].select("order_id", "payment_status"), "order_id")
    )
    bad = joined.where(~ok)
    return bad, {"mismatches_by_status": _group_counts(bad, "order_status", "payment_status")}


@check(
    "returns",
    "return_on_refunded_order",
    WARN,
    "returns belong to REFUNDED orders",
    needs=("orders",),
    sample=("return_id", "order_id", "order_status"),
)
def _return_status(f: Frames, now: datetime):
    bad = (
        f["returns"]
        .join(f["orders"].select("order_id", "order_status"), "order_id")
        .where(F.col("order_status") != "REFUNDED")
    )
    return bad, {"by_order_status": _group_counts(bad, "order_status")}


@check(
    "orders",
    "promotion_in_window",
    WARN,
    "orders with a promotion fall inside its start_date..end_date (IST business date)",
    needs=("promotions",),
    sample=("order_id", "promotion_id", "order_date_ist", "start_date", "end_date"),
)
def _promo_window(f: Frames, now: datetime):
    p = f["promotions"].select("promotion_id", "start_date", "end_date")
    return (
        f["orders"]
        .join(p, "promotion_id")
        .where((F.col("order_date_ist") < F.col("start_date")) | (F.col("order_date_ist") > F.col("end_date")))
    )


@check(
    "inventory_snapshots",
    "reserved_within_on_hand",
    WARN,
    "reserved_qty <= on_hand_qty",
    sample=("snapshot_id", "store_id", "product_id", "on_hand_qty", "reserved_qty"),
)
def _reserved(f: Frames, now: datetime):
    return f["inventory_snapshots"].where(F.col("reserved_qty") > F.col("on_hand_qty"))


@check(
    "order_lines",
    "sold_products_active",
    WARN,
    "order lines are for active products",
    needs=("products", "orders"),
    sample=("order_line_id", "order_id", "product_id", "order_status"),
)
def _inactive_products(f: Frames, now: datetime):
    inactive = f["products"].where(~F.col("is_active")).select("product_id")
    bad = f["order_lines"].join(inactive, "product_id").join(f["orders"].select("order_id", "order_status"), "order_id")
    return bad, {"by_order_status": _group_counts(bad, "order_status")}


@check(
    "orders",
    "store_active",
    WARN,
    "orders are at active stores",
    needs=("stores",),
    sample=("order_id", "store_id", "order_status"),
)
def _inactive_stores(f: Frames, now: datetime):
    inactive = f["stores"].where(~F.col("is_active")).select("store_id")
    bad = f["orders"].join(inactive, "store_id")
    return bad, {"by_store": _group_counts(bad, "store_id")}


@check(
    "returns",
    "return_not_in_future",
    WARN,
    "return_timestamp is not after the run time",
    sample=("return_id", "return_timestamp"),
)
def _future_returns(f: Frames, now: datetime):
    return f["returns"].where(F.col("return_timestamp") > F.lit(now.isoformat()).cast("timestamp"))


# ---------------------------------------------------------------- runner


def _run_registered(c: Check, frames: Frames, now: datetime) -> CheckResult:
    missing = [t for t in c.needs if t not in frames]
    if missing:
        return dq.skipped(c.name, c.table, c.severity, c.description, f"Silver table(s) not built yet: {missing}")
    out = c.fn(frames, now)
    violations, details = out if isinstance(out, tuple) else (out, None)
    return dq.expect_no_rows(c.name, c.table, c.severity, c.description, violations, list(c.sample) or None, details)


def table_checks(
    cfg: TableConfig,
    frames: Frames,
    cfgs: dict[str, TableConfig],
    stats: TableStats | None,
    now: datetime,
) -> list[CheckResult]:
    t = cfg.name
    results: list[CheckResult] = []
    if stats is not None:
        results.append(
            dq.expect_equal(
                "rows_reconcile",
                t,
                HARD,
                "silver rows + rejects = bronze rows",
                stats.silver_rows + stats.rejected_rows,
                stats.bronze_rows,
                silver_rows=stats.silver_rows,
                rejected_rows=stats.rejected_rows,
            )
        )
        if cfg.bronze_rows is not None:
            results.append(
                dq.expect_equal(
                    "bronze_rows_expected",
                    t,
                    WARN,
                    f"bronze has the expected {cfg.bronze_rows:,} rows",
                    stats.bronze_rows,
                    cfg.bronze_rows,
                )
            )

    df = frames.get(t)
    if df is None:
        results.append(dq.skipped("primary_key", t, HARD, "primary key checks", "Silver table not built yet"))
        return results
    results.append(dq.not_null(df, t, [cfg.primary_key]))
    results.append(dq.unique(df, t, [cfg.primary_key]))

    for fk in cfg.foreign_keys:
        parent = frames.get(fk.parent_table)
        if parent is None:
            results.append(
                dq.skipped(
                    f"fk_{fk.column}_{fk.parent_table}",
                    t,
                    HARD,
                    f"{t}.{fk.column} -> {fk.parent_table}.{fk.parent_column}",
                    f"Silver table {fk.parent_table} not built yet",
                )
            )
            continue
        results.append(
            dq.foreign_key(
                df,
                t,
                fk.column,
                parent,
                fk.parent_table,
                fk.parent_column,
                fk.nullable,
                sample_cols=[cfg.primary_key, fk.column],
            )
        )

    results.extend(_run_registered(c, frames, now) for c in REGISTRY if c.table == t)
    return results


def run_checks(
    tables: list[str],
    frames: Frames,
    cfgs: dict[str, TableConfig],
    stats: dict[str, TableStats],
    now: datetime,
) -> list[CheckResult]:
    """All checks owned by `tables`, against the Silver DataFrames in `frames`."""
    results: list[CheckResult] = []
    for t in tables:
        results.extend(table_checks(cfgs[t], frames, cfgs, stats.get(t), now))
    return results
