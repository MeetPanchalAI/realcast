"""Tools the harness executes, not the model.

This is the design that Bedrock's missing web search forced, and it is better than
what it replaced. With server-side web search the model does the fetching and
reports back what it found; the only record is its own account. Here every check is
a real HTTP request made by this repo's fetch layer — cached, retried, rate-limited,
and written to `fetch_log.jsonl` like any other request the pipeline makes.

So the division of labour is explicit:

* The **model** proposes candidate series codes and reads what came back.
* The **harness** decides whether a code resolves, and what it actually contains.

A code the model invents cannot survive, because the only way it reaches a config
is through `probe_series`, which either returns real observations or an error. That
closes the "is this number fetched or recalled" question by construction rather
than by trusting a citation.

`enumerate_series` is the discovery half. DBnomics can list every series a provider
publishes for one country at one frequency, which is how the agent finds
``Q.BR.NGDP_SA_XDC`` without a search engine — and it is enumeration rather than
guessing, which is the same rule the survey layer follows.
"""

from __future__ import annotations

import json
import logging
from typing import Any
from urllib.parse import quote

import pandas as pd

from realcast.agent import _survey_tools as survey_tools
from realcast.sources import worldbank
from realcast.sources.cache import FetchError, fetch_json

log = logging.getLogger(__name__)

DBNOMICS = "https://api.db.nomics.world/v22"
MAX_ENUMERATED = 400


# --------------------------------------------------------------------------
# Tool schemas handed to the model
# --------------------------------------------------------------------------

CORE_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "enumerate_series",
        "description": (
            "List the series a DBnomics dataset publishes for one country at one "
            "frequency. Use this FIRST to discover what exists — do not guess codes. "
            "Returns series codes with their human-readable names, filtered by an "
            "optional case-insensitive substring."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "provider": {
                    "type": "string",
                    "description": "DBnomics provider code, e.g. 'IMF', 'Eurostat', 'OECD'",
                },
                "dataset": {
                    "type": "string",
                    "description": "Dataset code, e.g. 'IFS' for IMF International Financial Statistics",
                },
                "iso2": {"type": "string", "description": "Two-letter country code, e.g. 'BR'"},
                "frequency": {
                    "type": "string",
                    "enum": ["A", "Q", "M"],
                    "description": "A=annual, Q=quarterly, M=monthly",
                },
                "contains": {
                    "type": "string",
                    "description": (
                        "Optional filter on the code or name, e.g. 'NGDP' for nominal GDP, "
                        "'PCPI' for consumer prices, 'WAGE' or 'EARN' for wages"
                    ),
                },
            },
            "required": ["provider", "dataset", "iso2", "frequency"],
        },
    },
    {
        "name": "probe_series",
        "description": (
            "Fetch a candidate series and report what it actually contains: observation "
            "count, first and last period, the latest values, its unit and seasonal "
            "adjustment flag, and its release date. This is the ONLY way a code becomes "
            "usable — a code that does not resolve here must not be proposed."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "provider": {
                    "type": "string",
                    "enum": ["dbnomics", "worldbank"],
                    "description": "Which API to probe",
                },
                "code": {
                    "type": "string",
                    "description": (
                        "For dbnomics: 'PROVIDER/DATASET/SERIES', e.g. "
                        "'IMF/IFS/Q.BR.NGDP_SA_XDC'. For worldbank: the indicator, "
                        "e.g. 'NY.GDP.MKTP.CN'"
                    ),
                },
                "iso3": {
                    "type": "string",
                    "description": "Three-letter country code — required for worldbank",
                },
            },
            "required": ["provider", "code"],
        },
    },
    {
        "name": "list_datasets",
        "description": (
            "List the datasets a DBnomics provider publishes, to find where a country's "
            "national statistics live. Useful when IMF/IFS does not carry what is needed."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "provider": {"type": "string", "description": "Provider code, e.g. 'Eurostat'"},
                "contains": {"type": "string", "description": "Optional name filter"},
            },
            "required": ["provider"],
        },
    },
]


# --------------------------------------------------------------------------
# Implementations
# --------------------------------------------------------------------------

def execute(name: str, payload: dict) -> str:
    """Run one tool call and return a JSON string for the model."""
    try:
        if name == "enumerate_series":
            return _json(_enumerate_series(**payload))
        if name == "probe_series":
            return _json(_probe_series(**payload))
        if name == "list_datasets":
            return _json(_list_datasets(**payload))
        if name in _SURVEY_DISPATCH:
            return _json(_SURVEY_DISPATCH[name](**payload))
        return _json({"error": f"unknown tool {name!r}"})
    except FetchError as exc:
        # A failed probe is a *useful* result, not an exception to hide: it tells the
        # model this code does not exist so it should stop proposing it.
        return _json({"ok": False, "error": str(exc)[:400]})
    except TypeError as exc:
        return _json({"ok": False, "error": f"bad arguments for {name}: {exc}"})
    except Exception as exc:  # noqa: BLE001
        log.warning("tool %s failed: %s", name, exc)
        return _json({"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:300]}"})


# No single tool result may exceed this. A research run is thirty-odd rounds and
# every result stays in the conversation for all of them, so one fat payload is
# paid for again on every subsequent turn. The US run died on exactly this:
# 2,237,501 tokens against a 1,000,000 limit, from repeated listings of
# census.gov directories. Truncating costs the tail of one result; not truncating
# costs the entire country.
MAX_TOOL_RESULT_CHARS = 24_000


def _json(payload: Any) -> str:
    text = json.dumps(payload, default=str, ensure_ascii=False)
    if len(text) <= MAX_TOOL_RESULT_CHARS:
        return text
    # Truncate the *serialised* form rather than guessing which field is fat, and
    # say so in-band: a silently shortened list reads as a short list, and the
    # model would conclude the directory holds fifty files when it holds fifty
    # thousand.
    kept = text[:MAX_TOOL_RESULT_CHARS]
    return json.dumps(
        {
            "truncated": True,
            "original_chars": len(text),
            "note": (
                "This result was too large to return in full and was cut off. Do NOT "
                "conclude the source is small — narrow the request instead: pass a "
                "pattern to list_files, or name a specific member to inspect_archive."
            ),
            "partial": kept,
        },
        ensure_ascii=False,
    )


def _enumerate_series(
    provider: str,
    dataset: str,
    iso2: str,
    frequency: str,
    contains: str = "",
) -> dict:
    """Ask DBnomics what it has, rather than constructing candidate codes."""
    dimensions = quote(json.dumps({"REF_AREA": [iso2.upper()], "FREQ": [frequency.upper()]}))
    url = f"{DBNOMICS}/series/{provider}/{dataset}?dimensions={dimensions}&limit=1000"
    payload = fetch_json(url)
    docs = (payload.get("series") or {}).get("docs") or []

    needle = contains.lower()
    matches = [
        {"code": f"{provider}/{dataset}/{d.get('series_code')}", "name": str(d.get("series_name", ""))[:110]}
        for d in docs
        if not needle
        or needle in str(d.get("series_code", "")).lower()
        or needle in str(d.get("series_name", "")).lower()
    ]

    if not docs:
        # Distinguish "wrong dimension names" from "country not covered" — the two
        # need different next steps and both return zero rows.
        return {
            "ok": False,
            "series_found": 0,
            "hint": (
                f"{provider}/{dataset} returned nothing for REF_AREA={iso2} FREQ={frequency}. "
                "Either this dataset does not cover the country, or it uses different "
                "dimension names than REF_AREA/FREQ. Try list_datasets, or another dataset."
            ),
        }

    return {
        "ok": True,
        "total_series_for_country": len(docs),
        "matching": len(matches),
        "series": matches[:MAX_ENUMERATED],
        "truncated": len(matches) > MAX_ENUMERATED,
    }


def _probe_series(provider: str, code: str, iso3: str = "") -> dict:
    """Fetch a candidate and report what it really is."""
    if provider == "worldbank":
        if not iso3:
            return {"ok": False, "error": "worldbank probes need iso3"}
        series, meta = worldbank.fetch_indicator(iso3.upper(), code)
        unit, adjustment, name = "", "", code
    else:
        from realcast.sources import dbnomics

        series, meta = dbnomics.fetch_series(code)
        unit = str(meta.get("unit") or "")
        adjustment = str(meta.get("adjustment") or "")
        name = str(meta.get("name") or "")

    tail = series.tail(3)
    result = {
        "ok": True,
        "code": code,
        "name": name[:160],
        "observations": int(len(series)),
        "first_period": str(series.index[0]),
        "last_period": str(series.index[-1]),
        "latest_values": {str(k): float(v) for k, v in tail.items()},
        "unit_reported_by_source": unit,
        "seasonal_adjustment_reported": adjustment,
        "source_release_date": meta.get("source_updated"),
        "harvested_at": meta.get("harvested_at"),
    }

    # Two automatic warnings, because these are the mistakes that survive review.
    warnings = []
    haystack = f"{name} {code}".lower()
    if any(flag in haystack for flag in ("_r_", "real", "constant", "chain", "volume", "kp2")):
        warnings.append(
            "This looks like a PRODUCER-DEFLATED REAL series. It is deflated by the GDP "
            "deflator, a different basket from the CPI, and the pipeline rejects it at load "
            "time. Find the NOMINAL equivalent."
        )
    if any(flag in haystack for flag in ("usd", "_xdc_usd", "d.usd", "dollar")):
        warnings.append(
            "This looks like a US DOLLAR series. Every money series must be in local "
            "currency; a USD series introduces an exchange rate."
        )
    magnitude = float(abs(series.iloc[-1])) if len(series) else 0.0
    if magnitude:
        result["latest_magnitude_hint"] = (
            f"latest value is {magnitude:,.0f} — infer the unit from this "
            f"(a top-40 economy's annual GDP is ~1e12 in plain local currency, "
            f"~1e6 if quoted in millions)"
        )
    if warnings:
        result["warnings"] = warnings
    return result


def _list_datasets(provider: str, contains: str = "") -> dict:
    url = f"{DBNOMICS}/datasets/{provider}?limit=1000"
    payload = fetch_json(url)
    docs = (payload.get("datasets") or {}).get("docs") or []
    needle = contains.lower()
    matches = [
        {"dataset": d.get("code"), "name": str(d.get("name", ""))[:110]}
        for d in docs
        if not needle
        or needle in str(d.get("code", "")).lower()
        or needle in str(d.get("name", "")).lower()
    ]
    return {"ok": True, "provider": provider, "matching": len(matches), "datasets": matches[:200]}


# ==========================================================================
# Survey discovery — the channel-3 tools
#
# Household survey microdata is a different kind of object from a macro time
# series: record-level files on a national statistics portal, not indexed
# observations in an aggregator. None of the three tools above can see it, which
# is why every survey config came back empty. These four close that.
# ==========================================================================

SURVEY_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "list_providers",
        "description": (
            "List the statistical providers DBnomics carries, optionally filtered. Use "
            "this to find a country's OWN national statistics office (Bundesbank, INSEE, "
            "ONS, BCB, ...) when IMF/IFS lacks what is needed — which is usually the case "
            "for monthly wage levels in local currency."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"contains": {"type": "string", "description": "Filter on code or name"}},
        },
    },
    {
        "name": "search_series",
        "description": (
            "Full-text search across DBnomics for a series. Weaker than enumerate_series "
            "but searches every provider at once — useful for finding which provider "
            "carries a wage or CPI series at all. Always probe_series what it returns."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "e.g. 'Germany monthly gross earnings'"},
                "limit": {"type": "integer", "description": "Max results, default 20"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "list_files",
        "description": (
            "List the files a statistics-office directory actually serves, and match them "
            "against a period pattern. This is how a survey's periods are ENUMERATED "
            "rather than guessed. Give a directory URL; optionally a regex with named "
            "groups y/m/q to extract the period. Revision suffixes in the pattern must be "
            "OPTIONAL — publishers add and drop them, and a pattern pinned to one "
            "convention silently stops seeing new years while the run still reports success."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Directory URL, ending in /"},
                "pattern": {
                    "type": "string",
                    "description": r"Optional regex, e.g. 'PNADC_(?P<q>\d{2})(?P<y>\d{4})(?:_\d+)?\.zip'",
                },
            },
            "required": ["url"],
        },
    },
    {
        "name": "probe_template",
        "description": (
            "Test a constructed download URL across a range of periods, for publishers "
            "that serve files but NO directory listing. Use this only after list_files "
            "has failed on the directory — a listing finds periods and renamings a "
            "template cannot. The signature that you need this: every URL on the site, "
            "including ones that obviously should differ, returns the same page.\n"
            "Each candidate is fetched and judged on its BYTES, not its status code: "
            "publishers like INDEC answer a missing file with HTTP 200 and an HTML error "
            "page, so a status check alone would invent periods that do not exist. "
            "Periods reported as published are real; ones reported missing are genuinely "
            "not served.\n"
            "Placeholders: {y} 2024, {yy} 24, {q} 1-4, {m} 7, {mm} 07. Period labels: "
            "'2024Q3' quarterly, '2024-07' monthly, '2024' annual — both ends alike."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "url_template": {
                    "type": "string",
                    "description": "e.g. 'https://host/eph/EPH_usu_{q}_Trim_{y}_txt.zip'",
                },
                "period_start": {"type": "string", "description": "e.g. '2016Q2'"},
                "period_end": {"type": "string", "description": "e.g. '2026Q1'"},
            },
            "required": ["url_template", "period_start", "period_end"],
        },
    },
    {
        "name": "inspect_archive",
        "description": (
            "Look INSIDE a remote archive without downloading it, using HTTP range "
            "requests against its table of contents. Reports each member's name and size, "
            "and for delimited files the COLUMN NAMES from the header row. This is the "
            "only way to fill value_column / weight_column / date_column / "
            "demographic_columns, which a survey config cannot work without.\n\n"
            "Returns structure only, never household records. For a fixed-width file with "
            "no header row it reports the record width and says a layout dictionary is "
            "needed — use list_files on the documentation directory, then parse_layout."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "URL of a .zip archive"},
                "member": {
                    "type": "string",
                    "description": "Optional member name to read a header from; default is the largest",
                },
            },
            "required": ["url"],
        },
    },
    {
        "name": "parse_layout",
        "description": (
            "Extract a fixed-width column layout from a SAS or Stata input statement "
            "(commonly shipped in a survey's documentation zip as input_*.sas or .txt). "
            "Returns name -> [start, width], which is exactly the column_spec a "
            "fixed_width survey config needs. Filter to the columns you want by name."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "URL of the documentation .zip"},
                "member": {"type": "string", "description": "Optional member; default is the input file"},
                "contains": {
                    "type": "string",
                    "description": "Optional comma-separated name filters, e.g. 'V403,V1028,Ano'",
                },
            },
            "required": ["url"],
        },
    },
    {
        "name": "dry_run_config",
        "description": (
            "Run a candidate configuration through the REAL pipeline and report whether it "
            "builds and what level it produces. This is the strongest verification "
            "available: it exercises unit scaling, the CPI identity, deseasonalisation and "
            "the annual reconciliation, not just whether codes resolve. Call it before "
            "emit_config whenever you have changed a unit or added a channel.\n\n"
            "It ALSO checks every survey you declared, by enumerating its index_url and "
            "parsing the newest period: read the `surveys` block and `surveys_ok` in the "
            "result. A config can report ok:true for the macro channels while its survey "
            "fails on enumeration or on missing columns — `surveys_ok: false` means you "
            "are not finished, so fix it and call this again rather than emitting."
        ),
        "input_schema": {"type": "object", "properties": {"config": {"type": "object"}}, "required": ["config"]},
    },
]


# The survey-discovery half, implemented in `_survey_tools`.
_SURVEY_DISPATCH = {
    "list_providers":  survey_tools.list_providers,
    "search_series":   survey_tools.search_series,
    "list_files":      survey_tools.list_files,
    "web_search":      survey_tools.web_search,
    "probe_template":  survey_tools.probe_template,
    "inspect_archive": survey_tools.inspect_archive,
    "parse_layout":    survey_tools.parse_layout,
    "dry_run_config":  survey_tools.dry_run_config,
}

# Everything the agent gets: macro-series discovery plus survey discovery.
    # Declared only when the provider hosts no search of its own — see
    # `Provider.needs_harness_search`. Two tools for one job would leave the model
    # no basis for choosing between them.
HARNESS_SEARCH_SCHEMA: dict[str, Any] = {
    "name": "web_search",
    "description": (
        "Search the web to LOCATE a candidate microdata directory or download URL. "
        "Use it when you do not already know where an agency publishes its "
        "record-level files — that is the case this tool exists for, and guessing "
        "from memory instead is how a country ends up with no survey. "
        "Results are candidates only: hand every URL to list_files, probe_template "
        "or inspect_archive before it reaches a config."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "e.g. 'INDEC EPH microdatos base usuaria descarga zip'",
            }
        },
        "required": ["query"],
    },
}

TOOL_SCHEMAS = CORE_TOOL_SCHEMAS + SURVEY_TOOL_SCHEMAS
