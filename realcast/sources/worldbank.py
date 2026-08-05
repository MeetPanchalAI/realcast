"""World Bank Indicators API — the annual anchor, population, and CPI.

Free, no key, stable codes. The three that matter:

===========================  ===================================================
``NY.GDP.MKTP.CN``           GDP, current **local currency**
``SP.POP.TOTL``              Population, total
``FP.CPI.TOTL``              Consumer price index
===========================  ===================================================

Note ``.CN`` not ``.CD``: ``CD`` is current *US dollars*, which would silently
introduce an exchange rate into a series that must stay in local currency. The
loader checks the indicator code and refuses a mismatch.

**Pagination is followed, not assumed away.** The response carries `pages`, and
this reads every one of them. Setting a large `per_page` and hoping it covers the
series is not the same thing: it works right up until an indicator exceeds it, at
which point the series is silently truncated and the missing tail reads as a
country that stopped reporting.
"""

from __future__ import annotations

import logging

import pandas as pd

from realcast.sources.cache import FetchError, fetch_json

log = logging.getLogger(__name__)

API = "https://api.worldbank.org/v2"
PER_PAGE = 1000
MAX_PAGES = 50  # backstop against a malformed `pages` value looping forever

GDP_LCU = "NY.GDP.MKTP.CN"
POPULATION = "SP.POP.TOTL"
CPI = "FP.CPI.TOTL"


def fetch_indicator(
    iso3: str,
    indicator: str,
    *,
    refresh: bool = False,
) -> tuple[pd.Series, dict]:
    """Annual series for one indicator, indexed by PeriodIndex[Y].

    Returns ``(series, metadata)`` where metadata carries the release date
    (`lastupdated`) and the pagination actually traversed.
    """
    records: list[tuple[int, float]] = []
    page = 1
    pages = 1
    last_updated: str | None = None
    url_first = ""

    while page <= pages and page <= MAX_PAGES:
        url = (
            f"{API}/country/{iso3}/indicator/{indicator}"
            f"?format=json&per_page={PER_PAGE}&page={page}"
        )
        if page == 1:
            url_first = url
        payload = fetch_json(url, refresh=refresh)

        if not isinstance(payload, list) or len(payload) < 2:
            message = str(payload[0]) if isinstance(payload, list) and payload else ""
            raise FetchError(
                f"World Bank returned no data block for {iso3}/{indicator} "
                f"(page {page}). {message}".strip()
            )

        meta, rows = payload[0] or {}, payload[1] or []
        pages = int(meta.get("pages") or 1)
        last_updated = meta.get("lastupdated") or last_updated

        records.extend(
            (int(row["date"]), float(row["value"]))
            for row in rows
            if row.get("value") is not None and str(row.get("date", "")).isdigit()
        )
        page += 1

    if page > MAX_PAGES:
        log.warning(
            "%s/%s: stopped at the %d-page backstop; the series may be incomplete",
            iso3,
            indicator,
            MAX_PAGES,
        )

    if not records:
        raise FetchError(
            f"World Bank has no non-null observations for {iso3}/{indicator}; "
            "the indicator may not be published for this country"
        )

    records.sort()
    index = pd.PeriodIndex([pd.Period(year=y, freq="Y") for y, _ in records], freq="Y")
    series = pd.Series([v for _, v in records], index=index, name=indicator).sort_index()

    metadata = {
        "provider": "worldbank",
        "code": indicator,
        "source_url": url_first,
        # The agency's own release date for the indicator.
        "source_updated": last_updated,
        "harvested_at": None,  # World Bank serves directly; there is no intermediary
        "pages_read": pages,
        "observations": int(len(series)),
    }
    return series, metadata


def annual_gdp_lcu(iso3: str, *, refresh: bool = False) -> tuple[pd.Series, dict]:
    series, meta = fetch_indicator(iso3, GDP_LCU, refresh=refresh)
    return series.rename("gdp_nominal_lcu"), meta


def population(iso3: str, *, refresh: bool = False) -> tuple[pd.Series, dict]:
    series, meta = fetch_indicator(iso3, POPULATION, refresh=refresh)
    return series.rename("population"), meta


def annual_cpi(iso3: str, *, refresh: bool = False) -> tuple[pd.Series, dict]:
    """Annual CPI. Only a fallback — Stage 1 needs monthly CPI to deflate
    quarterly and daily series, and this cannot supply the within-year shape."""
    series, meta = fetch_indicator(iso3, CPI, refresh=refresh)
    return series.rename("cpi_annual"), meta
