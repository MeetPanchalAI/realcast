"""One entry point for fetching any configured series.

`load_series` takes a `SeriesSpec` and returns a series in **canonical units** —
units of local currency for money, persons for population, index for prices —
having already checked that what came back matches what the config claimed.

Unit normalisation happens exactly here. Downstream code can then assume every
money series is in plain LCU, which is what makes the shared-CPI identity
checkable: a series still in millions would deflate to a real level a million
times off, and nothing later in the pipeline could tell that from a currency
redenomination.
"""

from __future__ import annotations

import logging
import warnings
from pathlib import Path

import pandas as pd

from realcast.provenance import Vintage
from realcast.schemas import Frequency, Measure, SeriesSpec, Unit
from realcast.sources import dbnomics, worldbank
from realcast.sources.cache import FetchError, fetch_text

log = logging.getLogger(__name__)

_WB_INDICATOR = {
    Measure.NOMINAL_GDP: worldbank.GDP_LCU,
    Measure.POPULATION: worldbank.POPULATION,
    Measure.CPI: worldbank.CPI,
}

_PANDAS_FREQ = {
    Frequency.ANNUAL: "Y",
    Frequency.QUARTERLY: "Q",
    Frequency.MONTHLY: "M",
    Frequency.DAILY: "D",
}


def load_series(spec: SeriesSpec, iso3: str, *, refresh: bool = False) -> tuple[pd.Series, dict]:
    """Fetch, normalise, and verify one configured series."""
    if spec.provider == "worldbank":
        series, meta = _load_worldbank(spec, iso3, refresh=refresh)
    elif spec.provider == "dbnomics":
        series, meta = dbnomics.fetch_series(spec.code, refresh=refresh)
    elif spec.provider in ("csv", "http_csv"):
        series, meta = _load_csv(spec, refresh=refresh)
    else:  # pragma: no cover - pydantic restricts the literal
        raise ValueError(f"unknown provider {spec.provider!r}")

    _check_frequency(series, spec)
    series = _to_canonical_units(series, spec)
    meta = {
        **meta,
        "declared_measure": str(spec.measure),
        "declared_unit": str(spec.unit),
        "declared_source_url": spec.source_url,
    }
    meta["seasonal_adjustment_verified"] = _check_adjustment(spec, meta)
    if spec.provider == "dbnomics":
        meta["harvest_lag_days"] = dbnomics.harvest_lag_days(meta)
    meta["vintage"] = Vintage.of(
        series,
        code=meta.get("code", spec.code),
        provider=spec.provider,
        source_updated=meta.get("source_updated"),
        harvested_at=meta.get("harvested_at"),
        source_url=meta.get("source_url", "") or spec.source_url,
    ).to_dict()
    return series, meta


def _load_worldbank(spec: SeriesSpec, iso3: str, *, refresh: bool) -> tuple[pd.Series, dict]:
    indicator = spec.code if "." in spec.code else _WB_INDICATOR.get(spec.measure, "")
    if not indicator:
        raise ValueError(f"no World Bank indicator known for measure {spec.measure}")
    if spec.measure is Measure.NOMINAL_GDP and indicator.endswith(".CD"):
        raise ValueError(
            f"{indicator} is in current US dollars. Every money series must be in local "
            "currency — use NY.GDP.MKTP.CN. A USD series would smuggle an exchange rate "
            "into a pipeline whose whole premise is that it has not."
        )
    return worldbank.fetch_indicator(iso3, indicator, refresh=refresh)


def _load_csv(spec: SeriesSpec, *, refresh: bool) -> tuple[pd.Series, dict]:
    """A two-column CSV (period, value), local path or URL.

    The escape hatch for a national series no aggregator republishes. Kept
    deliberately plain so a reviewer can diff the file against the source page.
    """
    if spec.provider == "http_csv":
        text = fetch_text(spec.code, refresh=refresh, suffix=".csv")
        frame = pd.read_csv(pd.io.common.StringIO(text))
    else:
        path = Path(spec.code)
        if not path.is_absolute():
            from realcast.config import REPO_ROOT

            path = REPO_ROOT / path
        if not path.exists():
            raise FetchError(f"CSV source {path} does not exist")
        frame = pd.read_csv(path)

    if frame.shape[1] < 2:
        raise FetchError(f"CSV source {spec.code} needs at least two columns (period, value)")
    period_col, value_col = frame.columns[0], frame.columns[1]
    freq = _PANDAS_FREQ[spec.frequency]
    index = pd.PeriodIndex([pd.Period(str(p), freq=freq) for p in frame[period_col]], freq=freq)
    series = pd.Series(
        pd.to_numeric(frame[value_col], errors="coerce").to_numpy(),
        index=index,
        name=spec.measure,
    ).dropna().sort_index()
    if series.empty:
        raise FetchError(f"CSV source {spec.code} parsed to zero numeric observations")
    # A local CSV has no upstream release date; its file mtime is the closest
    # honest stand-in, and recording None would be a silent gap rather than a
    # stated limitation.
    source_updated = None
    if spec.provider == "csv":
        try:
            source_updated = pd.Timestamp(Path(spec.code).stat().st_mtime, unit="s").isoformat()
        except OSError:
            pass
    return series, {
        "code": spec.code,
        "provider": spec.provider,
        "source_url": spec.code if spec.provider == "http_csv" else "",
        "source_updated": source_updated,
        "harvested_at": None,
        "observations": int(len(series)),
    }


def _check_frequency(series: pd.Series, spec: SeriesSpec) -> None:
    if not isinstance(series.index, pd.PeriodIndex):
        return
    actual = series.index.freqstr[0].upper()
    expected = _PANDAS_FREQ[spec.frequency][0].upper()
    # Pandas spells annual "Y" but "A" is still in circulation.
    if {actual, expected} == {"A", "Y"}:
        return
    if actual != expected:
        raise ValueError(
            f"{spec.code!r} is published at frequency {actual}, but the config declares "
            f"{expected}. Fix the config rather than resampling — a quarterly series "
            f"read as monthly would be silently mis-dated by two months."
        )


def _check_adjustment(spec: SeriesSpec, meta: dict) -> bool | None:
    """Cross-check the config's seasonal-adjustment claim against the source."""
    reported = dbnomics.declared_adjustment(meta) if spec.provider == "dbnomics" else None
    if reported is None:
        return None
    if reported != spec.seasonally_adjusted:
        raise ValueError(
            f"{spec.code!r}: the source reports seasonally_adjusted={reported}, the config "
            f"says {spec.seasonally_adjusted}. This flag changes what deflation does, so "
            "resolve it against the source page rather than picking a side."
        )
    return True


def _to_canonical_units(series: pd.Series, spec: SeriesSpec) -> pd.Series:
    """Scale money to plain LCU; leave persons and indices alone."""
    if spec.unit in (Unit.PERSONS, Unit.INDEX):
        return series
    scale = spec.unit.lcu_scale
    if scale != 1.0:
        log.debug("scaling %s by %g to reach plain LCU", spec.code, scale)
        return series * scale
    return series


def sanity_check_level(series: pd.Series, spec: SeriesSpec, name: str) -> None:
    """Warn on levels that suggest a unit error rather than an economy.

    A unit mistake survives every structural check — the series is the right
    shape, the right frequency, and internally consistent. Only its magnitude
    gives it away, so magnitude is what gets looked at.
    """
    if spec.measure is not Measure.NOMINAL_GDP or series.empty:
        return
    latest = float(series.iloc[-1])
    if spec.frequency is Frequency.ANNUAL and latest < 1e8:
        warnings.warn(
            f"{name}: latest annual nominal GDP is {latest:,.0f} in plain local currency, "
            f"which is implausibly small for a top-40 economy. Check the declared unit "
            f"({spec.unit}) — it is the usual cause.",
            stacklevel=2,
        )
