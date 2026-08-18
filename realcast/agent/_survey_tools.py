"""Implementations for the survey-discovery tools. Merged into `tools.py`.

Kept in its own module so `tools.py` stays readable: the macro-series tools query
one JSON API, while these reach into remote archives over range requests and run
the real pipeline, which is a different kind of work.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from realcast.sources.cache import fetch_json

log = logging.getLogger(__name__)

DBNOMICS = "https://api.db.nomics.world/v22"

# A record from a household survey is one household. Structure is what a config
# needs; the records themselves have no business in a model's context or a log.
MAX_COLUMNS_REPORTED = 300

LAYOUT_RE = re.compile(
    r"@\s*(?P<start>\d+)\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s+\$?\s*(?P<width>\d+)\s*\."
)


def list_providers(contains: str = "") -> dict:
    """Every provider DBnomics carries — including national statistics offices.

    The route to channel 4: IMF/IFS carries no monthly wage *levels* in local
    currency for any country checked, but national providers often do.
    """
    payload = fetch_json(f"{DBNOMICS}/providers?limit=1000")
    docs = (payload.get("providers") or {}).get("docs") or []
    needle = contains.lower()
    matches = [
        {"provider": d.get("code"), "name": str(d.get("name", ""))[:90]}
        for d in docs
        if not needle
        or needle in str(d.get("code", "")).lower()
        or needle in str(d.get("name", "")).lower()
    ]
    return {"ok": True, "total": len(docs), "matching": len(matches), "providers": matches[:150]}


def search_series(query: str, limit: int = 20) -> dict:
    from urllib.parse import quote_plus

    payload = fetch_json(f"{DBNOMICS}/search?q={quote_plus(query)}&limit={min(int(limit), 50)}")
    docs = (payload.get("results") or {}).get("docs") or []
    return {
        "ok": True,
        "hits": len(docs),
        "results": [
            {
                "provider": d.get("provider_code"),
                "dataset": d.get("code"),
                "name": str(d.get("name", ""))[:100],
            }
            for d in docs
        ],
        "note": "these are DATASETS, not series — run enumerate_series on a promising one",
    }


def list_files(url: str, pattern: str = "") -> dict:
    """Enumerate what a statistics-office directory actually serves."""
    from realcast.sources import discover as disc

    if not pattern:
        names = disc.list_directory(url)
        # Directory indexes carry sort links and navigation; they crowd out the files.
        useful = [
            n for n in names
            if not n.startswith("?") and "gov.br" not in n and n not in {"..", ".", ""}
        ]
        return {
            "ok": True,
            "entries": len(useful),
            "names": useful[:200],
            "note": "no pattern given, so no periods extracted — pass a regex to match periods",
        }

    try:
        found = disc.discover(url, pattern)
    except ValueError as exc:
        # A pattern matching nothing is the important failure: the publisher's naming
        # convention differs from what was assumed, and a run would report success.
        return {"ok": False, "error": str(exc)[:500]}

    return {
        "ok": True,
        "periods_found": len(found),
        "first_period": found[0].period,
        "last_period": found[-1].period,
        "files": [
            {
                "filename": f.filename,
                "period": f.period,
                "revision": f.revision or None,
                "url": f.url,
            }
            for f in found[:60]
        ],
        "note": (
            "cache keys are FILENAMES, not periods, so a re-released revision re-parses "
            "rather than being skipped as already done"
        ),
    }


def web_search(query: str) -> dict:
    """Search the web via Exa, for providers with no hosted search of their own.

    This is a DISCOVERY aid and nothing more. It proposes URLs; `list_files`,
    `probe_template` and `inspect_archive` still decide what is actually there, so
    the provenance guarantee is untouched — nothing reaches a config because a
    search result mentioned it.

    Exists because the alternative on Bedrock is recollection: the agent has to
    invent a microdata URL from memory, and a country whose naming convention it
    does not happen to know is simply unreachable.
    """
    import os

    import requests

    key = os.getenv("EXA_API_KEY", "")
    if not key:
        return {
            "ok": False,
            "error": "EXA_API_KEY is not set, so this provider has no search at all.",
            "hint": "Propose a directory URL from what you know of the agency and let "
                    "list_files or probe_template confirm or refute it.",
        }

    try:
        response = requests.post(
            "https://api.exa.ai/search",
            headers={"x-api-key": key},
            json={"query": query, "numResults": 6,
                  "contents": {"text": {"maxCharacters": 2000}}},
            timeout=60,
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:300]}"}

    results = response.json().get("results", [])
    return {
        "ok": True,
        "query": query,
        "results": [
            {"title": r.get("title"), "url": r.get("url"), "text": (r.get("text") or "")[:1500]}
            for r in results
        ],
        "note": "URLs here are candidates, not evidence — confirm each with list_files, "
                "probe_template or inspect_archive before it reaches a config",
    }


def probe_template(url_template: str, period_start: str, period_end: str) -> dict:
    """Test a constructed URL across a period range, for publishers with no listing.

    Reports the misses as well as the hits. A template resolving 9 of 10 quarters is
    a working config with one unpublished period; one resolving 2 of 90 is a wrong
    template that happens to hit something, and those look identical if you only
    report successes.
    """
    from realcast.sources import discover as disc

    try:
        candidates = disc.period_urls(url_template, period_start, period_end)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)[:400]}

    hits: list[dict] = []
    misses: list[dict] = []
    for period, url in candidates:
        result = disc.probe_url(url)
        (hits if result.exists else misses).append(
            {"period": period, "url": url, "reason": result.reason}
        )

    return {
        "ok": bool(hits),
        "periods_checked": len(candidates),
        "periods_published": len(hits),
        "span": f"{hits[0]['period']}..{hits[-1]['period']}" if hits else None,
        "published": [h["period"] for h in hits],
        "not_published": [{"period": m["period"], "why": m["reason"]} for m in misses[:12]],
        "sample_url": hits[0]["url"] if hits else candidates[0][1],
        "note": (
            "each hit was verified by its own bytes (archive magic), not by HTTP status — "
            "this publisher may answer missing files with 200 + HTML"
            if hits else
            "nothing resolved; the template is probably wrong. Re-check the filename "
            "convention against a URL you have already confirmed with inspect_archive"
        ),
    }


def inspect_archive(url: str, member: str = "") -> dict:
    """Look inside a remote archive over range requests. Structure only, never records."""
    from realcast.sources.remote_zip import first_lines, list_members, member_head

    members = [m for m in list_members(url) if not m.is_dir]
    listing = [
        {
            "name": m.name,
            "uncompressed_mb": round(m.uncompressed_size / 1e6, 2),
            "compressed_mb": round(m.compressed_size / 1e6, 2),
        }
        for m in sorted(members, key=lambda m: -m.uncompressed_size)
    ]

    if member:
        target = next((m for m in members if m.name == member), None)
        if target is None:
            return {"ok": False, "error": f"no member named {member!r}", "members": listing}
    else:
        delimited = [
            m for m in members
            if m.name.lower().endswith((".csv", ".txt", ".dat", ".tab", ".psv"))
        ]
        pool = delimited or members
        target = max(pool, key=lambda m: m.uncompressed_size) if pool else None

    result: dict[str, Any] = {
        "ok": True,
        "members": listing,
        "inspected": target.name if target else None,
    }
    if target is None:
        return result

    suffix = target.name.lower().rsplit(".", 1)[-1] if "." in target.name else ""
    if suffix in {"xls", "xlsx", "pdf", "zip", "doc", "docx", "rtf"}:
        result["structure"] = (
            f"{suffix} file — not a delimited data file. If this is a layout dictionary, "
            "look for an input_*.sas or input_*.txt sibling and use parse_layout on it."
        )
        return result

    blob = member_head(url, target, max_bytes=64 * 1024)
    lines = first_lines(blob, 2)
    if not lines:
        result["structure"] = "could not read a complete line from the member's head"
        return result

    header = lines[0]
    for delim, label in ((",", "comma"), (";", "semicolon"), ("\t", "tab"), ("|", "pipe")):
        parts = header.split(delim)
        # A header row has many fields and is mostly non-numeric. A data row of the
        # same shape would be mostly numbers.
        numeric = sum(1 for p in parts if p.strip().replace(".", "").replace("-", "").isdigit())
        if len(parts) > 3 and numeric < len(parts) / 2:
            names = [p.strip().strip('"').strip("'") for p in parts]
            result.update(
                file_format="csv",
                delimiter=label,
                column_count=len(names),
                columns=names[:MAX_COLUMNS_REPORTED],
                note="column NAMES only; no records are returned",
            )
            return result

    # No header row. Report the geometry, never the record itself.
    result.update(
        file_format="fixed_width",
        record_width_chars=len(header),
        structure=(
            f"fixed-width, no header row ({len(header)} chars per record). Column names are "
            "NOT in the data file — find the survey's documentation directory with "
            "list_files, then run parse_layout on its input_*.sas / input_*.txt."
        ),
        note="no records returned: one row here is one household",
    )
    return result


def parse_layout(url: str, member: str = "", contains: str = "") -> dict:
    """Extract fixed-width (start, width) pairs from a SAS/Stata input statement."""
    from realcast.sources.remote_zip import list_members, member_head

    members = [m for m in list_members(url) if not m.is_dir]
    if member:
        target = next((m for m in members if m.name == member), None)
    else:
        target = next(
            (
                m for m in members
                if "input" in m.name.lower() and m.name.lower().endswith((".sas", ".txt", ".do"))
            ),
            None,
        )
    if target is None:
        return {
            "ok": False,
            "error": "no input statement found in the archive",
            "members": [m.name for m in members],
        }

    # Layout files are small; read generously so no column is truncated away.
    text = member_head(url, target, max_bytes=512 * 1024).decode("latin-1", "replace")
    layout = {
        m.group("name"): [int(m.group("start")), int(m.group("width"))]
        for m in LAYOUT_RE.finditer(text)
    }
    if not layout:
        return {
            "ok": False,
            "error": f"no '@start name $width.' declarations found in {target.name}",
        }

    total = len(layout)
    # Exact names, not substrings. A substring filter is a trap here: PNADC's weight
    # variable V1028 is also the prefix of its 174 replicate weights V1028001..174,
    # so "V1028" returns 175 columns instead of 1 and buries the answer.
    wanted = {w.strip().lower() for w in contains.split(",") if w.strip()}
    if wanted:
        layout = {k: v for k, v in layout.items() if k.lower() in wanted}
        missing = sorted(wanted - {k.lower() for k in layout})
    else:
        missing = []

    result = {
        "ok": True,
        "source": target.name,
        "columns_in_file": total,
        "columns_returned": len(layout),
        "column_spec": dict(list(layout.items())[:120]),
        "note": "1-indexed (start, width) — exactly what a fixed_width survey config expects",
    }
    if missing:
        result["not_found"] = missing
        result["hint"] = (
            "names are matched exactly. Call again with no `contains` to see every "
            "column name, then pick the exact ones."
        )
    if not wanted and total > 120:
        result["truncated"] = (
            f"{total} columns in the file; showing the first 120. Pass `contains` with "
            f"exact names once you know which you need."
        )
    return result


def dry_run_config(config: dict) -> dict:
    """Build a candidate config through the real pipeline and report the outcome.

    The strongest verification available: it exercises unit scaling, the CPI
    identity, deseasonalisation and the annual reconciliation — not merely whether
    codes resolve. A config whose codes all resolve can still be wrong by 1e6.

    It also checks each declared survey, because for a while it did not, and that gap
    had teeth: Brazil's first successful survey run emitted an `index_url` pointing at
    a directory of year subdirectories rather than of archives, and an empty
    `column_spec` on a fixed-width file. Both are fatal at load time. The agent called
    this tool, saw `ok: true`, and reasonably concluded its config was verified — the
    survey it had just spent twenty-five tool calls discovering was simply not part of
    what got tested.
    """
    from realcast.agent.draft import ConfigDraft

    try:
        real = ConfigDraft.model_validate(config).to_config()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "stage": "validation", "error": f"{type(exc).__name__}: {exc}"[:600]}

    from realcast import stage1 as stage1_builder

    try:
        result = stage1_builder.build(real)
    except Exception as exc:  # noqa: BLE001
        # The most valuable failure: every code resolves but the pipeline rejects the
        # combination — a unit off by 1e6, a CPI that cannot be rebased, a coverage
        # gap. Reported verbatim so the model can fix the field that is actually wrong.
        return {"ok": False, "stage": "build", "error": f"{type(exc).__name__}: {exc}"[:600]}

    surveys = [_dry_run_survey(spec, anchor_end=result.daily.index[-1]) for spec in real.surveys]
    return {
        "ok": True,
        "stage": "built",
        "latest_real_per_capita": round(float(result.daily.iloc[-1]), 2),
        "currency": real.currency,
        "last_date": str(result.daily.index[-1].date()),
        "latest_annual_anchor": round(float(result.annual_anchor.iloc[-1]), 2),
        "benchmark_error": result.provenance.get("denton_worst_relative_error"),
        "within_year_shape": result.provenance.get("within_year_shape"),
        "cpi_base": result.price_basis.base_period,
        "validation": result.provenance.get("validation", {}).get("counts"),
        "surveys": surveys or "none configured — say in open_questions which refusal applied",
        "surveys_ok": all(s.get("ok") for s in surveys) if surveys else None,
        "sanity": (
            "Check the magnitude against the country's nominal GDP per capita divided by "
            "its CPI rise since the base year. If this is off by 1000 or 1e6, the "
            "declared unit is wrong."
        ),
    }


def _period_end(label: str):
    """The last calendar day of a `discover` period label, or None if unparseable.

    Labels come from `_period_label`: "2025Q4", "2025-03", "2025", or "unknown".
    `pd.Period` handles the first three; "unknown" is a real outcome for a pattern that
    matched a file but captured no period group, so it must not raise.
    """
    import pandas as pd

    try:
        return pd.Period(str(label)).to_timestamp(how="end").normalize()
    except Exception:  # noqa: BLE001
        return None


def _dry_run_survey(spec, *, anchor_end) -> dict:
    """Exercise one survey as far as one period's download allows.

    Deliberately bounded to the newest period. A full Stage 2 reads every period, and
    for PNADC that is fifty-odd archives — too much to spend inside an agent's
    verification loop. One period is enough to catch every mistake seen so far, because
    they are all structural: enumeration, format, and column names either work for one
    file or work for none.
    """
    import pandas as pd

    from realcast.sources import discover as disc
    from realcast.survey import load as load_survey, needed_columns

    out: dict = {"name": spec.name, "access_tier": spec.access_tier}

    # -- enumeration -------------------------------------------------------
    if not (spec.index_url or spec.url_template):
        out |= {
            "ok": bool(spec.local_dir),
            "enumeration": "no index_url or url_template; this survey relies on local_dir",
            "note": "a manual-tier survey cannot be verified here — say so in open_questions",
        }
        return out
    try:
        if spec.index_url and spec.file_pattern:
            if spec.subdir_pattern:
                found = disc.discover_nested(
                    spec.index_url, spec.subdir_pattern, spec.file_pattern
                )
                route = "index_url + subdir_pattern"
            else:
                found = disc.discover(spec.index_url, spec.file_pattern)
                route = "index_url"
        else:
            found = disc.discover_template(
                spec.url_template, spec.period_start, spec.period_end
            )
            route = "url_template"
    except Exception as exc:  # noqa: BLE001
        return out | {
            "ok": False,
            "stage": "enumeration",
            "error": f"{type(exc).__name__}: {exc}"[:400],
            "hint": (
                "index_url must be a directory that directly serves the archives. If the "
                "publisher nests them one level down (per-year folders), a single "
                "index_url cannot reach them — list_files the parent to see which level "
                "actually holds the files. If the publisher serves no listing at all — "
                "every path returning the same homepage is the signature — switch to "
                "url_template + period_start/period_end and let probe_template verify it."
            ),
        }
    out["route"] = route
    out |= {
        "periods_found": len(found),
        "span": f"{found[0].period}..{found[-1].period}",
        "newest_file": found[-1].filename,
    }

    # -- staleness ---------------------------------------------------------
    # The channel exists to carry the series past the national accounts. A survey that
    # ends before the anchor does is rejected downstream in `harmonise`, so surfacing it
    # here saves proposing a survey that can never be used. Compared at the period's own
    # end date rather than by year, so a survey ending 2025Q1 against an anchor ending
    # 2025-06-30 is correctly reported as too stale instead of passing on a year match.
    anchor_end = pd.Timestamp(anchor_end).normalize()
    newest = _period_end(found[-1].period)
    out["newest_period_ends"] = str(newest.date()) if newest is not None else "unparseable"
    out["reaches_past_anchor"] = None if newest is None else bool(newest > anchor_end)
    if newest is not None and newest <= anchor_end:
        out["staleness_warning"] = (
            f"newest period ends {newest.date()}, on or before the Stage 1 anchor "
            f"({anchor_end.date()}), so harmonise will reject this survey as unable to "
            f"extend the series. It is still worth configuring if the publisher releases "
            f"on a lag that will catch up; say so in notes."
        )

    # -- parse the newest period ------------------------------------------
    from realcast.sources.cache import fetch_bytes

    wanted = needed_columns(spec)
    try:
        path = fetch_bytes(found[-1].url)
        frame = load_survey(path, spec, columns=wanted)
    except Exception as exc:  # noqa: BLE001
        return out | {
            "ok": False,
            "stage": "parse",
            "columns_requested": wanted,
            "error": f"{type(exc).__name__}: {exc}"[:400],
        }

    missing = [c for c in wanted if c and c not in frame.columns]
    return out | {
        "ok": not missing,
        "stage": "parsed" if not missing else "columns_missing",
        "records_in_newest_period": int(len(frame)),
        "columns_found": [c for c in wanted if c in frame.columns],
        "columns_missing": missing,
    }
