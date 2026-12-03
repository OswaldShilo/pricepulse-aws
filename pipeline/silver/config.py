"""Load and validate tables.yaml into typed objects."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

import yaml

TYPES = ("string", "int", "money", "rate", "date", "timestamp", "boolean")


@dataclass(frozen=True)
class Column:
    name: str
    type: str
    source: str  # Bronze header

    @classmethod
    def parse(cls, d: dict) -> Column:
        if d.get("type") not in TYPES:
            raise ValueError(f"column {d.get('name')!r}: type must be one of {TYPES}, got {d.get('type')!r}")
        return cls(name=d["name"], type=d["type"], source=d.get("source", d["name"]))


@dataclass(frozen=True)
class ForeignKey:
    column: str
    parent_table: str
    parent_column: str
    nullable: bool = False


@dataclass(frozen=True)
class TableConfig:
    name: str
    primary_key: str
    pk_pattern: str
    columns: tuple[Column, ...]
    bronze_rows: int | None = None
    dedupe_by: str | None = None
    event_dates: dict[str, str] = field(default_factory=dict)
    foreign_keys: tuple[ForeignKey, ...] = ()

    @property
    def column_names(self) -> list[str]:
        return [c.name for c in self.columns]

    def column(self, name: str) -> Column:
        return next(c for c in self.columns if c.name == name)


def _parse_table(name: str, d: dict) -> TableConfig:
    cols = tuple(Column.parse(c) for c in d["columns"])
    names = [c.name for c in cols]
    if len(set(names)) != len(names):
        raise ValueError(f"{name}: duplicate column names")
    pk = d["primary_key"]
    if pk not in names:
        raise ValueError(f"{name}: primary_key {pk!r} is not a column")
    re.compile(d["pk_pattern"])
    dedupe_by = d.get("dedupe_by")
    if dedupe_by and dedupe_by not in names:
        raise ValueError(f"{name}: dedupe_by {dedupe_by!r} is not a column")
    events = d.get("event_dates") or {}
    for ts, _ in events.items():
        if ts not in names or next(c for c in cols if c.name == ts).type != "timestamp":
            raise ValueError(f"{name}: event_dates key {ts!r} must be a timestamp column")
    fks = []
    for fk in d.get("foreign_keys") or []:
        if fk["column"] not in names:
            raise ValueError(f"{name}: foreign key column {fk['column']!r} is not a column")
        parent, _, parent_col = fk["references"].partition(".")
        fks.append(ForeignKey(fk["column"], parent, parent_col, bool(fk.get("nullable", False))))
    return TableConfig(
        name=name,
        primary_key=pk,
        pk_pattern=d["pk_pattern"],
        columns=cols,
        bronze_rows=d.get("bronze_rows"),
        dedupe_by=dedupe_by,
        event_dates=dict(events),
        foreign_keys=tuple(fks),
    )


def load_config(path: str | Path | None = None) -> dict[str, TableConfig]:
    """Tables in YAML order. Reads the packaged tables.yaml by default (works from a Glue --extra-py-files zip)."""
    text = (
        Path(path).read_text(encoding="utf-8")
        if path
        else resources.files("pipeline.silver").joinpath("tables.yaml").read_text(encoding="utf-8")
    )
    raw = yaml.safe_load(text)["tables"]
    tables = {name: _parse_table(name, d) for name, d in raw.items()}
    for t in tables.values():
        for fk in t.foreign_keys:
            parent = tables.get(fk.parent_table)
            if not parent or fk.parent_column not in parent.column_names:
                raise ValueError(f"{t.name}.{fk.column}: unknown reference {fk.parent_table}.{fk.parent_column}")
    return tables
