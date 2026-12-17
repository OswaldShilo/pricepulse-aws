from __future__ import annotations

import pytest
from pyspark.sql.types import BooleanType, DateType, DecimalType, IntegerType, StringType, TimestampType

from pipeline.silver.config import load_config
from pipeline.silver.transform import AUDIT_COLS, REASON, read_bronze

SPARK_TYPES = {
    "string": StringType(),
    "int": IntegerType(),
    "money": DecimalType(12, 2),
    "rate": DecimalType(5, 4),
    "date": DateType(),
    "timestamp": TimestampType(),
    "boolean": BooleanType(),
}
TABLES = list(load_config())


def test_config_covers_the_eleven_bronze_tables():
    cfgs = load_config()
    assert sorted(cfgs) == sorted(
        [
            "customers",
            "stores",
            "suppliers",
            "products",
            "promotions",
            "orders",
            "order_lines",
            "payments",
            "returns",
            "inventory_snapshots",
            "price_changes",
        ]
    )
    assert sum(c.bronze_rows for c in cfgs.values()) == 598_719
    assert cfgs["suppliers"].column("is_active").source == "active"


@pytest.mark.spark
@pytest.mark.parametrize("table", TABLES)
def test_silver_schema_matches_config(spark, built, table):
    root, _ = built
    cfg = load_config()[table]
    df = spark.read.parquet(str(root / "silver" / table))
    expected = (
        [(c.name, SPARK_TYPES[c.type]) for c in cfg.columns]
        + [(d, DateType()) for d in cfg.event_dates.values()]
        + [("_ingested_at", TimestampType()), ("_source_file", StringType()), ("_run_id", StringType())]
    )
    assert [(f.name, f.dataType) for f in df.schema.fields] == expected


def test_event_tables_get_an_ist_date():
    cfgs = load_config()
    assert cfgs["orders"].event_dates == {"order_timestamp": "order_date_ist"}
    assert cfgs["payments"].event_dates == {"payment_timestamp": "payment_date_ist"}
    assert cfgs["returns"].event_dates == {"return_timestamp": "return_date_ist"}
    assert cfgs["inventory_snapshots"].event_dates == {"snapshot_timestamp": "snapshot_date_ist"}
    assert cfgs["price_changes"].event_dates == {"effective_timestamp": "effective_date_ist"}


@pytest.mark.spark
def test_rejects_keep_raw_strings_and_a_reason(spark, built):
    root, _ = built
    df = spark.read.parquet(str(root / "silver" / "_rejects" / "orders"))
    cfg = load_config()["orders"]
    assert df.columns == [*cfg.column_names, REASON, "raw_record", *AUDIT_COLS]
    assert all(isinstance(f.dataType, StringType) for f in df.schema.fields[: len(cfg.columns)])


@pytest.mark.spark
def test_header_drift_fails_instead_of_misreading(spark, tmp_path):
    cfg = load_config()["stores"]
    bad = tmp_path / "stores"
    bad.mkdir()
    (bad / "stores.csv").write_text(
        "store_id,store_name,town,country,store_type,opened_date,timezone,is_active\n"
        "ST0001,A,Chennai,IN,SUPERMARKET,2022-12-08,Asia/Kolkata,true\n"
    )
    with pytest.raises(Exception, match="(?i)header|schema"):
        read_bronze(spark, cfg, str(bad)).collect()
