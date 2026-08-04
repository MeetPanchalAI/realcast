"""World Bank Indicators API — the annual anchor, population, and CPI.

Free, no key, stable codes. The three that matter:

===========================  ===================================================
``NY.GDP.MKTP.CN``           GDP, current **local currency**
``SP.POP.TOTL``              Population, total
``FP.CPI.TOTL``              Consumer price index
===========================  ===================================================

Note ``.CN`` not ``.CD``: ``CD`` is current *US dollars*, which would silently
introduce an exchange rate into a series that must stay in local currency. The
loader checks the returned unit string and refuses a mismatch.
"""

from __future__ import annotations

import pandas as pd

from realcast.sources.cache import FetchError, fetch_json

API = "https://api.worldbank.org/v2"

GDP_LCU = "NY.GDP.MKTP.CN"
POPULATION = "SP.POP.TOTL"
CPI = "FP.CPI.TOTL"


def fetch_indicator(iso3: str, indicator: str, *, refresh: bool = False) -> pd.Series:
    """Annual series for one indicator, indexed by PeriodIndex[A]."""
    url = f"{API}/country/{iso3}/indicator/{indicator}?format=json&per_page=20000"
    payload = fetch_json(url, refresh=refresh)

    if not isinstance(payload, list) or len(payload) < 2:
        message = ""
        if isinstance(payload, list) and payload:
            message = str(payload[0])
        raise FetchError(
            f"World Bank returned no data block for {iso3}/{indicator}. {message}".strip()
        )

    rows = payload[1] or []
    records = [
        (int(row["date"]), float(row["value"]))
        for row in rows
        if row.get("value") is not None and str(row.get("date", "")).isdigit()
    ]
    if not records:
        raise FetchError(
            f"World Bank has no non-null observations for {iso3}/{indicator}; "
            "the indicator code may not be published for this country"
        )

    records.sort()
    index = pd.PeriodIndex([pd.Period(year=y, freq="Y") for y, _ in records], freq="Y")
    return pd.Series([v for _, v in records], index=index, name=indicator).sort_index()


def annual_gdp_lcu(iso3: str, *, refresh: bool = False) -> pd.Series:
    return fetch_indicator(iso3, GDP_LCU, refresh=refresh).rename("gdp_nominal_lcu")


def population(iso3: str, *, refresh: bool = False) -> pd.Series:
    return fetch_indicator(iso3, POPULATION, refresh=refresh).rename("population")


def annual_cpi(iso3: str, *, refresh: bool = False) -> pd.Series:
    """Annual CPI. Only a fallback — Stage 1 needs monthly CPI to deflate
    quarterly and daily series, and this cannot supply the within-year shape."""
    return fetch_indicator(iso3, CPI, refresh=refresh).rename("cpi_annual")
