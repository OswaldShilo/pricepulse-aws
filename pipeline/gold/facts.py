"""Gold facts, built from Silver. Every foreign key is a surrogate key and never NULL (see dims.py special rows).

Facts compute their keys with the same hash as the dimensions, so they only need Silver, not the Gold dims.
date_sk always comes from the IST business date (Silver <event>_date_ist), not the UTC date.

Silver WARN quirks are kept and flagged, never dropped:
    has_payment_mismatch    order_status and payment_status disagree (order_status decides is_sale)
    is_promo_out_of_window  the order date is outside the promotion's start_date..end_date
    is_order_refunded       fact_returns: whether the returned order is REFUNDED
    is_over_reserved        fact_inventory_daily: reserved_qty > on_hand_qty (available_qty is floored at 0)
Inactive products and stores are kept; is_active lives on dim_products / dim_stores.

TODO fact_competitor_pricing: add once competitor_prices lands in Silver (one row per product + competitor +
snapshot, with product_sk, date_sk, competitor price, our list price and the gap).
"""

from __future__ import annotations

from collections.abc import Callable

from pyspark.sql import Column, DataFrame, Window
from pyspark.sql import functions as F

from ..silver.checks import EXPECTED_PAYMENT
from .dims import GUEST_SK, NO_PROMOTION_SK, UNKNOWN_CUSTOMER_SK, UNKNOWN_SK, GoldContext, date_key, lookup_sk

SALE_STATUS = "COMPLETED"


def payment_consistent(order_status: Column, payment_status: Column) -> Column:
    """True when the payment status agrees with the order status (same rule as the Silver WARN check)."""
    ok = F.lit(False)
    for status, pays in EXPECTED_PAYMENT.items():
        ok = ok | ((order_status == status) & payment_status.isin(pays))
    return F.coalesce(ok, F.lit(False))


def _ist_hour(ts: str, tz: str) -> Column:
    return F.hour(F.from_utc_timestamp(F.col(ts), tz))


def _store_customer_promo_sks(ctx: GoldContext, df: DataFrame) -> DataFrame:
    s = ctx.silver
    df = lookup_sk(df, "store_id", s("stores"), "store_id", "store_sk")
    df = lookup_sk(df, "customer_id", s("customers"), "customer_id", "customer_sk", GUEST_SK, UNKNOWN_CUSTOMER_SK)
    return lookup_sk(df, "promotion_id", s("promotions"), "promotion_id", "promotion_sk", NO_PROMOTION_SK, UNKNOWN_SK)


def order_context(ctx: GoldContext) -> DataFrame:
    """Silver orders + their payment, keys and quirk flags. Shared by the order-level facts."""
    s = ctx.silver
    one_payment = Window.partitionBy("order_id").orderBy(F.col("payment_timestamp").desc_nulls_last(), "payment_id")
    pay = (
        s("payments")
        .withColumn("__rn", F.row_number().over(one_payment))
        .where("__rn = 1")
        .select("order_id", "payment_method", "payment_status")
    )
    promo = s("promotions").select(
        F.col("promotion_id").alias("__promo"), F.col("start_date").alias("__start"), F.col("end_date").alias("__end")
    )
    o = (
        s("orders")
        .join(pay, "order_id", "left")
        .join(F.broadcast(promo), F.col("promotion_id") == F.col("__promo"), "left")
        .withColumn("is_sale", F.coalesce(F.col("order_status") == SALE_STATUS, F.lit(False)))
        .withColumn("has_payment_mismatch", ~payment_consistent(F.col("order_status"), F.col("payment_status")))
        .withColumn(
            "is_promo_out_of_window",
            F.coalesce(
                (F.col("order_date_ist") < F.col("__start")) | (F.col("order_date_ist") > F.col("__end")), F.lit(False)
            ),
        )
        .withColumn("date_sk", date_key("order_date_ist"))
        .withColumn("order_hour_ist", _ist_hour("order_timestamp", ctx.business_tz))
        .drop("__promo", "__start", "__end")
    )
    return _store_customer_promo_sks(ctx, o)


def fact_orders_daily(ctx: GoldContext) -> DataFrame:
    """One row per order, every status. is_sale marks the COMPLETED ones."""
    lines = (
        ctx.silver("order_lines")
        .groupBy("order_id")
        .agg(F.count(F.lit(1)).alias("line_count"), F.sum("quantity").alias("units"))
    )
    o = order_context(ctx).join(lines, "order_id", "left")
    return o.select(
        "order_id",
        "date_sk",
        "store_sk",
        "customer_sk",
        "promotion_sk",
        "order_timestamp",
        "order_hour_ist",
        "order_status",
        "is_sale",
        "channel",
        "payment_method",
        "payment_status",
        "has_payment_mismatch",
        "is_promo_out_of_window",
        F.coalesce("line_count", F.lit(0)).alias("line_count"),
        F.coalesce("units", F.lit(0)).cast("bigint").alias("units"),
        "subtotal",
        "tax_amount",
        "shipping_amount",
        "total_amount",
        # total_amount is subtotal + tax in the source; shipping is billed on top of it.
        (F.col("total_amount") + F.coalesce("shipping_amount", F.lit(0)))
        .cast("decimal(13,2)")
        .alias("billed_total_incl_shipping"),
        "currency",
    )


def fact_sales(ctx: GoldContext) -> DataFrame:
    """One row per order line of a COMPLETED order."""
    s = ctx.silver
    orders = (
        order_context(ctx)
        .where("is_sale")
        .select(
            "order_id",
            "date_sk",
            "store_sk",
            "customer_sk",
            "promotion_sk",
            "order_hour_ist",
            "has_payment_mismatch",
            "is_promo_out_of_window",
        )
    )
    cost = s("products").select(F.col("product_id").alias("__pid"), F.col("unit_cost").alias("unit_cost"))
    lines = (
        s("order_lines")
        .drop("promotion_id", "currency")  # the order's promotion is the one the sale is attributed to
        .join(orders, "order_id")
        .join(F.broadcast(cost), F.col("product_id") == F.col("__pid"), "left")
    )
    lines = lookup_sk(lines, "product_id", s("products"), "product_id", "product_sk")
    line_cost = (F.col("quantity") * F.col("unit_cost")).cast("decimal(14,2)")
    return lines.select(
        "order_line_id",
        "order_id",
        "line_number",
        "date_sk",
        "store_sk",
        "customer_sk",
        "product_sk",
        "promotion_sk",
        "order_hour_ist",
        "quantity",
        "unit_price",
        "discount_amount",
        "line_amount",
        "unit_cost",
        line_cost.alias("line_cost"),
        (F.col("line_amount") - line_cost).cast("decimal(14,2)").alias("gross_margin"),
        "has_payment_mismatch",
        "is_promo_out_of_window",
    )


def _order_keys(ctx: GoldContext) -> DataFrame:
    return order_context(ctx).select(
        "order_id",
        F.col("store_sk").alias("__store_sk"),
        F.col("customer_sk").alias("__order_customer_sk"),
        "order_status",
    )


def fact_payments(ctx: GoldContext) -> DataFrame:
    p = ctx.silver("payments").join(_order_keys(ctx), "order_id", "left")
    return p.select(
        "payment_id",
        "order_id",
        date_key("payment_date_ist").alias("date_sk"),
        F.coalesce("__store_sk", F.lit(UNKNOWN_SK)).cast("bigint").alias("store_sk"),
        F.coalesce("__order_customer_sk", F.lit(UNKNOWN_CUSTOMER_SK)).cast("bigint").alias("customer_sk"),
        "payment_timestamp",
        "payment_method",
        "payment_status",
        "provider",
        "amount",
        "currency",
        "order_status",
        (~payment_consistent(F.col("order_status"), F.col("payment_status"))).alias("has_payment_mismatch"),
    )


def fact_returns(ctx: GoldContext) -> DataFrame:
    """Order-level returns: no product_sk, no quantity (the source doesn't say which lines came back)."""
    s = ctx.silver
    orders = s("orders").select("order_id", F.col("customer_id").alias("__order_customer_id"))
    r = (
        s("returns")
        .join(_order_keys(ctx), "order_id", "left")
        .join(orders, "order_id", "left")
        .withColumn("__customer_id", F.coalesce("customer_id", "__order_customer_id"))
    )
    r = lookup_sk(r, "__customer_id", s("customers"), "customer_id", "customer_sk", GUEST_SK, UNKNOWN_CUSTOMER_SK)
    return r.select(
        "return_id",
        "order_id",
        date_key("return_date_ist").alias("date_sk"),
        F.coalesce("__store_sk", F.lit(UNKNOWN_SK)).cast("bigint").alias("store_sk"),
        "customer_sk",
        "return_timestamp",
        "reason",
        "return_status",
        "refund_amount",
        "order_status",
        F.coalesce(F.col("order_status") == "REFUNDED", F.lit(False)).alias("is_order_refunded"),
    )


def fact_inventory_daily(ctx: GoldContext) -> DataFrame:
    """Latest snapshot per store + product + IST day. Semi-additive: never sum stock across days."""
    s = ctx.silver
    latest = Window.partitionBy("store_id", "product_id", "snapshot_date_ist").orderBy(
        F.col("snapshot_timestamp").desc_nulls_last(), F.col("snapshot_id").desc()
    )
    inv = s("inventory_snapshots").withColumn("__rn", F.row_number().over(latest)).where("__rn = 1")
    inv = lookup_sk(inv, "store_id", s("stores"), "store_id", "store_sk")
    inv = lookup_sk(inv, "product_id", s("products"), "product_id", "product_sk")
    available = F.greatest(F.col("on_hand_qty") - F.col("reserved_qty"), F.lit(0))
    return inv.select(
        date_key("snapshot_date_ist").alias("date_sk"),
        "store_sk",
        "product_sk",
        "snapshot_id",
        "snapshot_timestamp",
        "on_hand_qty",
        "reserved_qty",
        available.alias("available_qty"),
        "reorder_point",
        F.coalesce(F.col("reserved_qty") > F.col("on_hand_qty"), F.lit(False)).alias("is_over_reserved"),
        F.coalesce(available <= F.col("reorder_point"), F.lit(False)).alias("is_below_reorder_point"),
        F.coalesce(F.col("on_hand_qty") <= 0, F.lit(False)).alias("is_out_of_stock"),
    )


def fact_price_changes(ctx: GoldContext) -> DataFrame:
    s = ctx.silver
    pc = lookup_sk(s("price_changes"), "product_id", s("products"), "product_id", "product_sk")
    pc = lookup_sk(pc, "store_id", s("stores"), "store_id", "store_sk")
    change = F.col("new_price") - F.col("old_price")
    return pc.select(
        "price_change_id",
        date_key("effective_date_ist").alias("date_sk"),
        "product_sk",
        "store_sk",
        "effective_timestamp",
        "old_price",
        "new_price",
        change.cast("decimal(13,2)").alias("price_change"),
        F.when(F.col("old_price") > 0, F.round(change / F.col("old_price") * 100, 2))
        .cast("decimal(9,2)")
        .alias("price_change_pct"),
        "reason",
    )


FACTS: dict[str, Callable[[GoldContext], DataFrame]] = {
    "fact_sales": fact_sales,
    "fact_orders_daily": fact_orders_daily,
    "fact_payments": fact_payments,
    "fact_returns": fact_returns,
    "fact_inventory_daily": fact_inventory_daily,
    "fact_price_changes": fact_price_changes,
}

# fact (or aggregate) -> {foreign key column: dimension}. Drives the Gold FK checks.
FOREIGN_KEYS: dict[str, dict[str, str]] = {
    "fact_sales": {
        "date_sk": "dim_date",
        "store_sk": "dim_stores",
        "customer_sk": "dim_customers",
        "product_sk": "dim_products",
        "promotion_sk": "dim_promotions",
    },
    "fact_orders_daily": {
        "date_sk": "dim_date",
        "store_sk": "dim_stores",
        "customer_sk": "dim_customers",
        "promotion_sk": "dim_promotions",
    },
    "fact_payments": {"date_sk": "dim_date", "store_sk": "dim_stores", "customer_sk": "dim_customers"},
    "fact_returns": {"date_sk": "dim_date", "store_sk": "dim_stores", "customer_sk": "dim_customers"},
    "fact_inventory_daily": {"date_sk": "dim_date", "store_sk": "dim_stores", "product_sk": "dim_products"},
    "fact_price_changes": {"date_sk": "dim_date", "store_sk": "dim_stores", "product_sk": "dim_products"},
    "agg_daily_sales": {"date_sk": "dim_date", "store_sk": "dim_stores"},
    "dim_products": {"supplier_sk": "dim_suppliers"},
}

# The grain of each fact: these columns identify one row.
GRAIN: dict[str, list[str]] = {
    "fact_sales": ["order_line_id"],
    "fact_orders_daily": ["order_id"],
    "fact_payments": ["payment_id"],
    "fact_returns": ["return_id"],
    "fact_inventory_daily": ["store_sk", "product_sk", "date_sk"],
    "fact_price_changes": ["price_change_id"],
    "agg_daily_sales": ["date_sk", "store_sk"],
}
