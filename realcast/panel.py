"""The published panel: a declared schema, validated before every write.

Without this the panel's shape is whatever the last run's DataFrame happened to
produce. That is fine until a refactor renames a column or changes a dtype, at
which point every downstream consumer breaks — or worse, silently coerces and
keeps working on the wrong thing.

The schema is written out alongside the data as `panel_schema.json`, so a consumer
can validate independently rather than inferring the contract from a sample.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

SCHEMA_VERSION = "1.0.0"


@dataclass(frozen=True)
class Column:
    name: str
    dtype: str
    nullable: bool
    description: str
    unit: str = ""


PANEL_COLUMNS: tuple[Column, ...] = (
    Column("iso3", "string", False, "ISO 3166-1 alpha-3 country code"),
    Column("date", "datetime64[ns]", False, "Observation date (daily, tz-naive UTC)"),
    Column(
        "real_gdp_pc_lcu",
        "float64",
        False,
        "Real GDP per capita, annualised rate, in local currency at the run's CPI base",
        unit="local currency per person per year",
    ),
    Column(
        "source",
        "string",
        False,
        "'stage1' where national accounts cover the date; 'nowcast' where the value is "
        "modelled from indicators past the last published quarter",
    ),
    Column("currency", "string", False, "ISO 4217 code of the local currency"),
    Column(
        "cpi_base_period",
        "string",
        False,
        "The base period all real values are expressed in — without it the level is "
        "uninterpretable and two runs on different bases look comparable",
    ),
    Column(
        "cpi_fingerprint",
        "string",
        False,
        "Digest of the exact CPI vintage used, so a revision is detectable after the fact",
    ),
)

REQUIRED = tuple(c.name for c in PANEL_COLUMNS)


class SchemaViolation(ValueError):
    """The panel does not match its declared schema."""


def schema_dict() -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "primary_key": ["iso3", "date"],
        "columns": [
            {
                "name": c.name,
                "dtype": c.dtype,
                "nullable": c.nullable,
                "unit": c.unit,
                "description": c.description,
            }
            for c in PANEL_COLUMNS
        ],
    }


def empty_panel() -> pd.DataFrame:
    """A correctly-typed empty panel, for a run in which nothing built."""
    return pd.DataFrame({c.name: pd.Series(dtype=c.dtype) for c in PANEL_COLUMNS})


def coerce(frame: pd.DataFrame) -> pd.DataFrame:
    """Put a frame into the declared column order and dtypes."""
    missing = [c for c in REQUIRED if c not in frame.columns]
    if missing:
        raise SchemaViolation(f"panel is missing required column(s): {', '.join(missing)}")

    out = frame.loc[:, list(REQUIRED)].copy()
    for column in PANEL_COLUMNS:
        if column.dtype.startswith("datetime"):
            out[column.name] = pd.to_datetime(out[column.name]).dt.tz_localize(None)
        else:
            out[column.name] = out[column.name].astype(column.dtype)
    return out


def validate(frame: pd.DataFrame) -> None:
    """Raise unless `frame` satisfies the declared schema.

    Called before the panel is written, not after. A schema check that runs after
    publication tells you what you already shipped.
    """
    extra = [c for c in frame.columns if c not in REQUIRED]
    if extra:
        raise SchemaViolation(
            f"panel has undeclared column(s): {', '.join(extra)}. Add them to "
            "PANEL_COLUMNS so consumers know the contract changed."
        )
    if list(frame.columns) != list(REQUIRED):
        raise SchemaViolation(
            f"panel column order is {list(frame.columns)}, expected {list(REQUIRED)}"
        )

    for column in PANEL_COLUMNS:
        actual = str(frame[column.name].dtype)
        if actual != column.dtype:
            raise SchemaViolation(
                f"column {column.name!r} has dtype {actual}, expected {column.dtype}"
            )
        if not column.nullable and frame[column.name].isna().any():
            count = int(frame[column.name].isna().sum())
            raise SchemaViolation(
                f"column {column.name!r} is non-nullable but has {count} null value(s)"
            )

    if frame.empty:
        return

    duplicated = frame.duplicated(subset=["iso3", "date"]).sum()
    if duplicated:
        raise SchemaViolation(
            f"{duplicated} duplicated (iso3, date) row(s). The panel's primary key must "
            "be unique or any downstream join silently multiplies rows."
        )

    bad = frame.loc[~(frame["real_gdp_pc_lcu"] > 0), "real_gdp_pc_lcu"]
    if len(bad):
        raise SchemaViolation(
            f"{len(bad)} non-positive real_gdp_pc_lcu value(s); a real per-capita level "
            "cannot be zero or negative and this usually means a failed join"
        )

    unknown = set(frame["source"].unique()) - {"stage1", "nowcast"}
    if unknown:
        raise SchemaViolation(f"column 'source' has unexpected value(s): {sorted(unknown)}")

    # One currency and one CPI base per country, or the country's series is not on
    # a single basis and its own values are not comparable to each other.
    for key in ("currency", "cpi_base_period", "cpi_fingerprint"):
        counts = frame.groupby("iso3")[key].nunique()
        mixed = counts[counts > 1]
        if len(mixed):
            raise SchemaViolation(
                f"{key!r} varies within {list(mixed.index)} — that country's rows are not "
                "on one basis, so its own values cannot be compared to each other"
            )


def write(frame: pd.DataFrame, path: Path) -> pd.DataFrame:
    """Coerce, validate, then write atomically. Returns the written frame."""
    out = coerce(frame) if not frame.empty else empty_panel()
    validate(out)

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    out.to_csv(tmp, index=False)
    tmp.replace(path)

    import json

    schema_path = path.parent / "panel_schema.json"
    schema_path.write_text(json.dumps(schema_dict(), indent=2), encoding="utf-8")
    return out
