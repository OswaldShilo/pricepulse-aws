"""Data-quality check helpers. Each check returns a CheckResult; the caller decides what a HARD failure does."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pyspark.sql import Column, DataFrame
from pyspark.sql import functions as F

SAMPLE_ROWS = 5


class Severity(StrEnum):
    HARD = "HARD"  # fails the run (non-zero exit)
    WARN = "WARN"  # reported only


class Status(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    SKIPPED = "skipped"


@dataclass
class CheckResult:
    name: str
    table: str
    severity: Severity
    status: Status
    description: str
    failed_rows: int = 0
    details: dict[str, Any] = field(default_factory=dict)
    sample: list[dict[str, Any]] = field(default_factory=list)
    seconds: float = 0.0

    @property
    def is_hard_failure(self) -> bool:
        return self.severity is Severity.HARD and self.status is Status.FAIL

    @property
    def is_warning(self) -> bool:
        return self.severity is Severity.WARN and self.status is Status.FAIL

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["severity"], d["status"] = self.severity.value, self.status.value
        return d


def _jsonable(v: Any) -> Any:
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, datetime | date):
        return v.isoformat()
    return v


def rows_to_dicts(df: DataFrame, n: int = SAMPLE_ROWS) -> list[dict[str, Any]]:
    return [{k: _jsonable(v) for k, v in r.asDict().items()} for r in df.limit(n).collect()]


def skipped(name: str, table: str, severity: Severity, description: str, reason: str) -> CheckResult:
    return CheckResult(name, table, severity, Status.SKIPPED, description, details={"reason": reason})


def expect_no_rows(
    name: str,
    table: str,
    severity: Severity,
    description: str,
    violations: DataFrame,
    sample_cols: list[str | Column] | None = None,
    details: dict[str, Any] | None = None,
) -> CheckResult:
    """The generic check: `violations` holds the offending rows; zero rows means pass."""
    t0 = time.perf_counter()
    n = violations.count()
    sample = rows_to_dicts(violations.select(*sample_cols) if sample_cols else violations) if n else []
    return CheckResult(
        name,
        table,
        severity,
        Status.FAIL if n else Status.PASS,
        description,
        failed_rows=n,
        details=details or {},
        sample=sample,
        seconds=round(time.perf_counter() - t0, 2),
    )


def expect_equal(
    name: str, table: str, severity: Severity, description: str, actual: int, expected: int, **details: Any
) -> CheckResult:
    ok = actual == expected
    return CheckResult(
        name,
        table,
        severity,
        Status.PASS if ok else Status.FAIL,
        description,
        failed_rows=0 if ok else abs(actual - expected),
        details={"actual": actual, "expected": expected, **details},
    )


def not_null(df: DataFrame, table: str, cols: list[str], severity: Severity = Severity.HARD) -> CheckResult:
    cond = None
    for c in cols:
        cond = F.col(c).isNull() if cond is None else cond | F.col(c).isNull()
    return expect_no_rows(
        f"{'_'.join(cols)}_not_null", table, severity, f"{', '.join(cols)} is never null", df.where(cond), cols
    )


def unique(df: DataFrame, table: str, cols: list[str], severity: Severity = Severity.HARD) -> CheckResult:
    dupes = df.groupBy(*cols).count().where(F.col("count") > 1)
    return expect_no_rows(f"{'_'.join(cols)}_unique", table, severity, f"{', '.join(cols)} is unique", dupes)


def foreign_key(
    child: DataFrame,
    table: str,
    col: str,
    parent: DataFrame,
    parent_table: str,
    parent_col: str,
    nullable: bool,
    severity: Severity = Severity.HARD,
    sample_cols: list[str] | None = None,
) -> CheckResult:
    """Every child.col value exists in parent.parent_col. NULL passes only when the FK is nullable."""
    keys = parent.select(F.col(parent_col).alias("__fk")).distinct()
    unmatched = child.where(F.col(col).isNotNull()).join(keys, F.col(col) == F.col("__fk"), "left_anti")
    if not nullable:
        unmatched = unmatched.unionByName(child.where(F.col(col).isNull()))
    rule = f"{table}.{col} -> {parent_table}.{parent_col}" + (" (when not null)" if nullable else "")
    return expect_no_rows(f"fk_{col}_{parent_table}", table, severity, rule, unmatched, sample_cols or [col])
