"""DBnomics — quarterly GDP, monthly CPI, monthly wages.

DBnomics republishes national statistical offices, Eurostat, OECD and the IMF
behind one free API, which is what makes 40 countries tractable without 40
bespoke scrapers. A series code is ``provider/dataset/series``, e.g.
``Eurostat/namq_10_gdp/Q.CP_MEUR.NSA.B1GQ.DE``.

Whether a series is seasonally adjusted is read from the *source metadata*
where DBnomics exposes it, and cross-checked against what the config claims.
Getting that flag wrong silently changes what deflation does downstream, so a
disagreement is raised rather than resolved by preferring one side.
"""

from __future__ import annotations

import pandas as pd

from realcast.sources.cache import FetchError, fetch_json

API = "https://api.db.nomics.world/v22"

# DBnomics reports frequency either as a single letter or as a full word,
# depending on the provider. Both forms are accepted rather than assumed.
_FREQ_ALIAS = {
    "A": "Y",
    "Y": "Y",
    "Q": "Q",
    "M": "M",
    "D": "D",
    "ANNUAL": "Y",
    "YEARLY": "Y",
    "QUARTERLY": "Q",
    "MONTHLY": "M",
    "DAILY": "D",
    "WEEKLY": "W",
    "BI-ANNUAL": "Y",
}


def _parse_periods(periods: list[str], freq: str) -> pd.PeriodIndex:
    """DBnomics periods are ISO-ish strings: 2024, 2024-Q1, 2024-01, 2024-01-15."""
    target = _FREQ_ALIAS.get(freq.strip().upper())
    if target is None:
        raise FetchError(
            f"unsupported DBnomics frequency {freq!r}; known: "
            f"{', '.join(sorted(set(_FREQ_ALIAS)))}"
        )
    return pd.PeriodIndex([pd.Period(p, freq=target) for p in periods], freq=target)


def fetch_series(code: str, *, refresh: bool = False) -> tuple[pd.Series, dict]:
    """Fetch one DBnomics series. Returns ``(values, metadata)``.

    `code` is ``provider/dataset/series``.
    """
    parts = code.strip("/").split("/")
    if len(parts) != 3:
        raise FetchError(
            f"DBnomics code {code!r} must be 'provider/dataset/series' (three parts, got {len(parts)})"
        )
    url = f"{API}/series/{'/'.join(parts)}?observations=true"
    payload = fetch_json(url, refresh=refresh)

    docs = (payload or {}).get("series", {}).get("docs") or []
    if not docs:
        raise FetchError(f"DBnomics returned no series for {code!r} — check the code exists")
    doc = docs[0]

    periods = doc.get("period") or []
    values = doc.get("value") or []
    if not periods:
        raise FetchError(f"DBnomics series {code!r} has no observations")

    freq = doc.get("@frequency") or doc.get("frequency") or ""
    if not freq:
        # Infer from the period string shape when the provider omits the field.
        sample = str(periods[0])
        freq = "Q" if "-Q" in sample else "M" if len(sample) == 7 else "D" if len(sample) == 10 else "A"

    index = _parse_periods([str(p) for p in periods], freq)
    series = pd.Series(values, index=index, name=parts[-1], dtype="object")
    series = pd.to_numeric(series, errors="coerce").dropna().sort_index()
    if series.empty:
        raise FetchError(f"DBnomics series {code!r} has no numeric observations")

    dataset = payload.get("dataset") or {}
    metadata = {
        "provider": "dbnomics",
        "code": code,
        "source_url": f"https://db.nomics.world/{code}",
        "name": doc.get("series_name") or doc.get("dataset_name") or "",
        "frequency": freq,
        "unit": doc.get("unit") or doc.get("UNIT") or "",
        "adjustment": doc.get("s_adj") or doc.get("adjustment") or doc.get("S_ADJ") or "",
        # Two distinct dates, deliberately both recorded. `updated_at` is when the
        # underlying agency last changed the dataset; `indexed_at` is when DBnomics
        # harvested it. A stale harvest of a fresh release is otherwise invisible —
        # the data looks current because the series name says so.
        "source_updated": dataset.get("updated_at"),
        "harvested_at": dataset.get("indexed_at") or doc.get("indexed_at"),
        "first": str(series.index[0]),
        "last": str(series.index[-1]),
        "observations": int(len(series)),
    }
    return series, metadata


def harvest_lag_days(metadata: dict) -> int | None:
    """Days between the agency updating a series and the aggregator harvesting it.

    Surfaced in provenance because a large lag means the pipeline is serving data
    the source has already superseded.
    """
    updated, harvested = metadata.get("source_updated"), metadata.get("harvested_at")
    if not updated or not harvested:
        return None
    try:
        return int((pd.Timestamp(harvested).tz_localize(None) - pd.Timestamp(updated)).days)
    except (ValueError, TypeError):
        return None


def declared_adjustment(metadata: dict) -> bool | None:
    """Read seasonal adjustment out of provider metadata, if it says.

    Returns True (adjusted), False (not adjusted), or None (source is silent —
    the config's claim stands, and the run records that it was unverified).
    """
    flag = str(metadata.get("adjustment", "")).strip().upper()
    if not flag:
        return None
    if flag in {"SA", "SCA", "S", "SEASONALLY ADJUSTED", "Y"}:
        return True
    if flag in {"NSA", "NS", "N", "UNADJUSTED", "NOT SEASONALLY ADJUSTED"}:
        return False
    return None
