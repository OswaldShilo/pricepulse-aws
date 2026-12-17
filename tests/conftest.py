"""Shared fixtures: one local SparkSession, and a tiny lake built from tests/fixtures/*.csv."""

from __future__ import annotations

import dataclasses
import shutil
from pathlib import Path

import pytest

from pipeline.common.spark import get_spark
from pipeline.silver.config import load_config
from pipeline.silver.run import run

FIXTURES = Path(__file__).parent / "fixtures"


def pytest_collection_modifyitems(config, items):
    """Every test that starts Spark (the `spark` fixture, directly or through built/silver/gold) must be marked
    @pytest.mark.spark, so `pytest -m "not spark"` reliably runs everything else on machines without Java."""
    uses_spark = [i for i in items if "spark" in getattr(i, "fixturenames", ())]
    unmarked = [i.nodeid for i in uses_spark if not i.get_closest_marker("spark")]
    if unmarked:
        raise pytest.UsageError("these tests use Spark but lack @pytest.mark.spark:\n  " + "\n  ".join(unmarked))


@pytest.fixture(scope="session")
def spark():
    s = get_spark("local", app_name="pricepulse-tests")
    yield s
    s.stop()


@pytest.fixture(scope="session")
def cfgs():
    """tables.yaml, minus the production row counts (fixtures are tiny)."""
    return {name: dataclasses.replace(c, bronze_rows=None) for name, c in load_config().items()}


def make_lake(root: Path, tables=None) -> Path:
    """Copy fixtures into the lake layout bronze/<table>/<table>.csv."""
    for csv in sorted(FIXTURES.glob("*.csv")):
        if tables is None or csv.stem in tables:
            dest = root / "bronze" / csv.stem
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy(csv, dest / csv.name)
    return root


@pytest.fixture(scope="session")
def built(spark, cfgs, tmp_path_factory):
    """Run the whole Silver job once on the fixtures. Returns (lake root, report)."""
    root = make_lake(tmp_path_factory.mktemp("lake"))
    report = run(None, root=str(root), spark=spark, cfgs=cfgs, run_id="test-run")
    return root, report


@pytest.fixture(scope="session")
def silver(spark, built):
    """Read a Silver table (or "_rejects/<table>") back as a list of row dicts."""
    root, _ = built

    def read(table: str) -> list[dict]:
        return [r.asDict() for r in spark.read.parquet(str(root / "silver" / table)).collect()]

    return read
