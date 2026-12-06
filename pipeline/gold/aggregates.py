"""agg_daily_sales: one row per IST business day + store, sales (COMPLETED orders) only.

Lines and orders are aggregated separately, each by date + store, and only then joined. Joining lines to orders
first would repeat every order total once per line (an order with 3 lines would count 3 bills and 3x revenue).
"""

from __future__ import annotations

from pyspark.sql import DataFrame
from pyspark.sql import functions as F

from .dims import GoldContext
from .facts import fact_orders_daily, fact_sales

KEYS = ["date_sk", "store_sk"]
MONEY = "decimal(18,2)"


def build_agg_daily_sales(sales: DataFrame, orders: DataFrame) -> DataFrame:
    lines = sales.groupBy(*KEYS).agg(
        F.sum("quantity").cast("bigint").alias("units_sold"),
        F.count(F.lit(1)).alias("line_count"),
        F.countDistinct("product_sk").alias("distinct_products"),
        F.sum("line_amount").cast(MONEY).alias("line_revenue"),
        F.sum("line_cost").cast(MONEY).alias("line_cost"),
        F.sum("gross_margin").cast(MONEY).alias("gross_margin"),
    )
    bills = (
        orders.where("is_sale")
        .groupBy(*KEYS)
        .agg(
            F.count(F.lit(1)).alias("bill_count"),
            F.sum("subtotal").cast(MONEY).alias("subtotal"),
            F.sum("tax_amount").cast(MONEY).alias("tax_amount"),
            F.sum("shipping_amount").cast(MONEY).alias("shipping_amount"),
            F.sum("total_amount").cast(MONEY).alias("total_amount"),
            F.sum("billed_total_incl_shipping").cast(MONEY).alias("billed_total_incl_shipping"),
        )
    )
    j = bills.join(lines, KEYS, "full")
    zero_filled = [
        F.coalesce(F.col(c), F.lit(0)).cast(t).alias(c)
        for c, t in [
            ("bill_count", "bigint"),
            ("units_sold", "bigint"),
            ("line_count", "bigint"),
            ("distinct_products", "bigint"),
            ("line_revenue", MONEY),
            ("line_cost", MONEY),
            ("gross_margin", MONEY),
            ("subtotal", MONEY),
            ("tax_amount", MONEY),
            ("shipping_amount", MONEY),
            ("total_amount", MONEY),
            ("billed_total_incl_shipping", MONEY),
        ]
    ]
    return j.select(
        *KEYS,
        F.when(F.col("date_sk") > 0, F.to_date(F.col("date_sk").cast("string"), "yyyyMMdd")).alias("business_date"),
        *zero_filled,
    ).withColumn(
        "avg_bill_value",
        F.when(F.col("bill_count") > 0, F.round(F.col("total_amount") / F.col("bill_count"), 2)).cast(MONEY),
    )


def agg_daily_sales(ctx: GoldContext) -> DataFrame:
    return build_agg_daily_sales(fact_sales(ctx), fact_orders_daily(ctx))


AGGREGATES = {"agg_daily_sales": agg_daily_sales}
