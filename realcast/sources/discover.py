"""Enumerate what a publisher *actually serves* right now.

This module exists because of one specific, recurring failure mode: a config
that hard-codes a file list, or a regex tuned to one year's naming convention,
keeps working forever while silently serving stale data. The run reports
"N periods available, N cached, 0 to fetch" and looks perfectly healthy — while
the most recent year of fieldwork was never even *listed*.

Two rules follow, and both are enforced here rather than left to each config:

1. **Never claim a file exists without evidence from the publisher.** Ask the
   directory what it has, and where there is no directory, ask each candidate URL
   directly. What is forbidden is *assuming*, not *constructing*.
2. **Match loosely on decoration, strictly on period.** Publishers add and drop
   revision suffixes without warning. A pattern must pin down the *period* and
   treat everything around it as optional, or a suffix change makes whole years
   invisible.

Rule 1 used to read "enumerate, never generate", on the reasoning that a generated
404 tells you nothing — you cannot separate "not released yet" from "never
existed". That reasoning was sound about *unverified* generation and wrong as a
blanket ban, and it cost us Argentina: INDEC publishes every EPH quarter at a
perfectly regular URL and serves **no directory index anywhere** — every path
returns the same homepage — so `discover` could not reach a survey that is fully
open and machine-fetchable.

`discover_template` is the answer, and it keeps the original concern intact by
resolving the ambiguity the old rule only avoided: probe each candidate and read
the *response body*, not the status code. A real archive announces itself with
magic bytes; a missing one comes back as HTML. That distinction is what makes
"not released" and "never existed" separable, and it is why generation is safe
here and was not before. Publishers that soft-404 — INDEC answers `200 OK` with a
7KB HTML page for a file that does not exist — are the reason status alone will
not do.

Enumeration is still the default and still preferred: it discovers periods and
naming changes you did not predict, and a template cannot. Reach for a template
only when the publisher serves no index.

`DiscoveredFile` therefore keeps the full filename, not just the period: a
publisher that re-releases a revised period gives it the same period and a new
filename, and a cache keyed on period alone would never re-parse the revision.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from urllib.parse import urljoin

from realcast.sources import cache
from realcast.sources.cache import fetch_text

log = logging.getLogger(__name__)

# Matches href="..." and bare FTP-style listing entries alike.
_HREF = re.compile(r"""href\s*=\s*["']([^"'>]+)["']""", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class DiscoveredFile:
    """One period's file, as the publisher currently serves it."""

    filename: str
    url: str
    period: str
    # Everything the pattern matched that is not the period — a revision date,
    # a build stamp. Part of the cache key, so a revision re-parses.
    revision: str = ""

    @property
    def cache_key(self) -> str:
        return self.filename


def list_directory(index_url: str, *, refresh: bool = False) -> list[str]:
    """Return every entry an index links to, as written in the href.

    The link is kept whole rather than reduced to a basename. A plain directory
    listing links to bare filenames and the two are the same thing, but a
    *landing page* links into subdirectories — INDEC's legacy index sits at
    `/bases-de-datos.asp` and points at `ftp/cuadros/menusuperior/eph/t303_dta.zip`.
    Keeping only `t303_dta.zip` and rejoining it to the index URL produced
    `/bases-de-datos.asp/t303_dta.zip`, which 404s. Every period enumerated from
    such a page was unreachable, and the failure surfaced only at download time.

    Callers that want the filename should use `resolve_name`.
    """
    html = fetch_text(index_url, refresh=refresh, suffix=".html")
    hrefs = [h for h in _HREF.findall(html) if resolve_name(h) not in {"", "..", "."}]
    if not hrefs:
        # Some FTP-over-HTTP listings are plain text, one name per line.
        hrefs = [line.strip().split()[-1] for line in html.splitlines() if line.strip()]
    return list(dict.fromkeys(hrefs))


def resolve_name(href: str) -> str:
    """The filename an href points at, ignoring any directory path."""
    return href.split("?")[0].rstrip("/").split("/")[-1]


def resolve_url(index_url: str, href: str) -> str:
    """Absolute URL for `href` as found on the page at `index_url`.

    A trailing slash is added when the index is a *directory* whose URL lacks
    one, because `urljoin` would otherwise discard its last segment. It is not
    added when the index is a *page* — there, ordinary relative resolution
    against the page's own directory is exactly right.
    """
    looks_like_a_page = "." in index_url.rstrip("/").split("/")[-1]
    base = index_url if (index_url.endswith("/") or looks_like_a_page) else index_url + "/"
    return urljoin(base, href)


def discover_nested(
    index_url: str,
    subdir_pattern: str,
    file_pattern: str,
    *,
    refresh: bool = False,
) -> list[DiscoveredFile]:
    """Enumerate files one directory level below `index_url`.

    For publishers that shard a survey across per-year folders. IBGE is the case
    that forced it: PNAD Contínua lives at `Microdados/<year>/PNADC_qqyyyy.zip`,
    so a single-directory `discover` pointed at the parent finds no zips at all,
    and pointed at one year finds that year alone. A config naming `2025/` reported
    4 quarters and looked perfectly healthy while 53 of 57 were never listed —
    exactly the silent staleness this module exists to prevent, one level up.

    `subdir_pattern` selects which children to descend into, so a stray
    `Documentacao/` alongside the year folders costs nothing. A subdirectory that
    matches but holds no matching file is skipped rather than fatal: publishers
    create next year's folder before filling it.
    """
    compiled = re.compile(subdir_pattern)
    entries = list_directory(index_url, refresh=refresh)
    found: list[DiscoveredFile] = []
    searched = 0

    for href in entries:
        name = resolve_name(href)
        if not compiled.search(name):
            continue
        child = resolve_url(index_url, href)
        if not child.endswith("/"):
            child += "/"
        searched += 1
        try:
            found.extend(discover(child, file_pattern, refresh=refresh))
        except (ValueError, Exception) as exc:  # noqa: BLE001
            # An empty or unreadable year is normal; only a total miss is an error.
            log.debug("no match under %s (%s)", child, exc)

    if not found:
        raise ValueError(
            f"{index_url} has {searched} subdirectory(ies) matching {subdir_pattern!r} "
            f"but none contain a file matching {file_pattern!r}. Either the subdirectory "
            "pattern selects the wrong folders, or the file pattern is wrong."
        )

    found.sort(key=lambda f: (f.period, f.revision))
    log.info(
        "discovered %d file(s) across %d subdirectory(ies) of %s spanning %s..%s",
        len(found), searched, index_url, found[0].period, found[-1].period,
    )
    return found


def discover(
    index_url: str,
    pattern: str,
    *,
    refresh: bool = False,
) -> list[DiscoveredFile]:
    """Find every file under `index_url` matching `pattern`.

    `pattern` is a regex with named groups identifying the period. Recognised
    group names: ``y``/``year``, ``m``/``month``, ``q``/``quarter``. Any other
    named group is treated as decoration and folded into ``revision``.

    A pattern that matches nothing raises: given the directory *was* readable,
    zero matches means the pattern is wrong, and returning an empty list would
    present that as "no data published yet".
    """
    compiled = re.compile(pattern)
    entries = list_directory(index_url, refresh=refresh)
    found: list[DiscoveredFile] = []

    for href in entries:
        # Match on the filename, resolve on the full href: a landing page links
        # into subdirectories, and a pattern written against filenames must keep
        # working there.
        name = resolve_name(href)
        match = compiled.search(name)
        if not match:
            continue
        groups = match.groupdict()
        period = _period_label(groups)
        revision = "".join(
            str(v) for k, v in groups.items() if v and k not in _PERIOD_GROUPS
        )
        found.append(
            DiscoveredFile(
                filename=name,
                url=resolve_url(index_url, href),
                period=period,
                revision=revision,
            )
        )

    if not found:
        raise ValueError(
            f"{index_url} lists {len(entries)} entries but none match {pattern!r}. "
            "The publisher's naming convention has probably changed — a pattern that "
            "matches nothing would otherwise read as 'nothing published'."
        )

    found.sort(key=lambda f: (f.period, f.revision))
    log.info(
        "discovered %d file(s) at %s spanning %s..%s",
        len(found),
        index_url,
        found[0].period,
        found[-1].period,
    )
    return found


_PERIOD_GROUPS = {"y", "year", "m", "month", "q", "quarter"}

# Two-digit years pivot here. Statistical microdata does not predate this, and no
# publisher ships files dated more than a year ahead, so anything at or above the
# pivot is 19xx and everything below it is 20xx.
_CENTURY_PIVOT = 70


def _expand_year(year: str) -> int:
    """Turn a captured year group into a four-digit year.

    Without this a pattern capturing `(?P<y>\\d{2})` — which is what a `t324.zip`
    style filename forces — produced period `0024Q3`: sorted before everything,
    rendered as year 24 AD, and silently wrong rather than loudly broken.
    """
    value = int(year)
    if len(year.strip()) <= 2:
        return 1900 + value if value >= _CENTURY_PIVOT else 2000 + value
    return value


def _period_label(groups: dict[str, str | None]) -> str:
    year = groups.get("y") or groups.get("year") or ""
    month = groups.get("m") or groups.get("month")
    quarter = groups.get("q") or groups.get("quarter")
    if year and quarter:
        return f"{_expand_year(year):04d}Q{int(quarter)}"
    if year and month:
        return f"{_expand_year(year):04d}-{int(month):02d}"
    if year:
        return f"{_expand_year(year):04d}"
    return "unknown"


# What a real archive looks like in its first bytes. A publisher that soft-404s
# answers with HTML, which matches none of these.
_MAGIC: tuple[tuple[bytes, str], ...] = (
    (b"PK\x03\x04", "zip"),
    (b"PK\x05\x06", "zip (empty)"),
    (b"Rar!\x1a\x07", "rar"),
    (b"\x1f\x8b", "gzip"),
    (b"7z\xbc\xaf\x27\x1c", "7z"),
    (b"BZh", "bzip2"),
    (b"\xfd7zXZ", "xz"),
    (b"$FL2", "spss/sav"),
    (b"<stata_dta", "stata"),
)

_TEMPLATE_FIELD = re.compile(r"\{(y|yy|q|m|mm|mon|Mon|MON)\}")

# Month abbreviations, because publishers name files by month rather than number
# more often than the numeric placeholders suggest. The US CPS is the case that
# forced it: every monthly file is `jan24pub.zip`, 73 of them confirmed
# downloadable, and the whole survey was unreachable for want of `{mon}`.
_MONTH_ABBR = (
    "jan", "feb", "mar", "apr", "may", "jun",
    "jul", "aug", "sep", "oct", "nov", "dec",
)


@dataclass(frozen=True, slots=True)
class ProbeResult:
    """What a URL turned out to be, on the evidence of its own first bytes."""

    url: str
    exists: bool
    reason: str
    status: int = 0
    content_type: str = ""
    kind: str = ""


def probe_url(url: str, *, refresh: bool = False) -> ProbeResult:
    """Decide whether `url` is a real file, from the response body not the status.

    Conservative on purpose: anything that is not recognisably an archive or a
    statistical file is reported as absent. A false negative costs one period; a
    false positive puts an HTML error page into the pipeline as microdata.
    """
    status, content_type, head = cache.head_bytes(url, refresh=refresh)

    if status == 0:
        return ProbeResult(url, False, "request failed")
    if status == 404:
        return ProbeResult(url, False, "HTTP 404", status=status)
    if status >= 400:
        return ProbeResult(url, False, f"HTTP {status}", status=status, content_type=content_type)

    for magic, kind in _MAGIC:
        if head.startswith(magic):
            return ProbeResult(url, True, f"{kind} magic bytes", status, content_type, kind)

    if "html" in content_type.lower() or head.lstrip()[:15].lower().startswith((b"<!doctype", b"<html")):
        # The soft-404 signature: a success status carrying an error page.
        return ProbeResult(
            url, False, "HTTP 200 but the body is HTML — a soft 404, not a file",
            status, content_type,
        )
    return ProbeResult(
        url, False,
        f"unrecognised content ({content_type or 'no content-type'}); "
        f"first bytes {head[:12]!r}",
        status, content_type,
    )


def period_urls(template: str, start: str, end: str) -> list[tuple[str, str]]:
    """Expand `template` over every period from `start` to `end` inclusive.

    Periods are written the way they are labelled elsewhere in the pipeline:
    ``2024Q3`` quarterly, ``2024-07`` monthly, ``2024`` annual. Placeholders are
    ``{y}`` four-digit year, ``{yy}`` two-digit, ``{q}`` quarter, ``{m}`` month,
    ``{mm}`` zero-padded month.
    """
    fields = set(_TEMPLATE_FIELD.findall(template))
    if not fields:
        raise ValueError(
            f"url_template {template!r} contains no period placeholder; expected at "
            "least one of {y} {yy} {q} {m} {mm}"
        )

    out: list[tuple[str, str]] = []
    for label, parts in _walk_periods(start, end):
        url = template
        for key, value in parts.items():
            url = url.replace("{" + key + "}", value)
        if _TEMPLATE_FIELD.search(url):
            raise ValueError(
                f"url_template {template!r} uses a placeholder the {start}..{end} range "
                f"cannot fill — a quarterly range cannot supply {{m}}, nor a monthly one {{q}}"
            )
        out.append((label, url))
    return out


_QUARTERLY = re.compile(r"^(\d{4})Q([1-4])$")
_MONTHLY = re.compile(r"^(\d{4})-(\d{2})$")
_ANNUAL = re.compile(r"^(\d{4})$")


def _walk_periods(start: str, end: str) -> list[tuple[str, dict[str, str]]]:
    """Every period label from `start` to `end`, with its template substitutions."""
    for pattern, step in ((_QUARTERLY, "q"), (_MONTHLY, "m"), (_ANNUAL, "a")):
        first, last = pattern.match(start.strip()), pattern.match(end.strip())
        if first and last:
            break
    else:
        raise ValueError(
            f"period range {start!r}..{end!r} is not a matching pair of period labels "
            "(expected 2024Q3, 2024-07 or 2024, both ends the same shape)"
        )

    out: list[tuple[str, dict[str, str]]] = []
    if step == "q":
        y0, q0, y1, q1 = (int(first[1]), int(first[2]), int(last[1]), int(last[2]))
        cursor, stop = y0 * 4 + (q0 - 1), y1 * 4 + (q1 - 1)
        while cursor <= stop:
            year, quarter = divmod(cursor, 4)
            out.append((f"{year}Q{quarter + 1}",
                        {"y": f"{year}", "yy": f"{year % 100:02d}", "q": f"{quarter + 1}"}))
            cursor += 1
    elif step == "m":
        y0, m0, y1, m1 = (int(first[1]), int(first[2]), int(last[1]), int(last[2]))
        cursor, stop = y0 * 12 + (m0 - 1), y1 * 12 + (m1 - 1)
        while cursor <= stop:
            year, month = divmod(cursor, 12)
            abbr = _MONTH_ABBR[month]
            out.append((f"{year}-{month + 1:02d}",
                        {"y": f"{year}", "yy": f"{year % 100:02d}",
                         "m": f"{month + 1}", "mm": f"{month + 1:02d}",
                         "mon": abbr, "Mon": abbr.capitalize(), "MON": abbr.upper()}))
            cursor += 1
    else:
        for year in range(int(first[1]), int(last[1]) + 1):
            out.append((f"{year}", {"y": f"{year}", "yy": f"{year % 100:02d}"}))

    if not out:
        raise ValueError(f"period range {start!r}..{end!r} runs backwards")
    return out


def discover_template(
    template: str,
    start: str,
    end: str,
    *,
    refresh: bool = False,
) -> list[DiscoveredFile]:
    """Find every period a publisher actually serves at a constructed URL.

    For publishers that serve files but no index. Each candidate is probed and
    kept only if the response body proves it is a file, so the returned list is
    evidence of what exists rather than an assumption about it — the same
    standard `discover` meets by reading a directory.

    Gaps are expected and normal: a probe that comes back HTML means that period
    is not published, which is exactly what a directory listing would have told
    us. Zero hits across the whole range raises, because that means the template
    is wrong rather than that a publisher released nothing.
    """
    candidates = period_urls(template, start, end)
    found: list[DiscoveredFile] = []
    misses: list[str] = []

    for period, url in candidates:
        result = probe_url(url, refresh=refresh)
        if result.exists:
            found.append(
                DiscoveredFile(filename=url.rstrip("/").split("/")[-1], url=url, period=period)
            )
        else:
            misses.append(f"{period} ({result.reason})")

    if not found:
        raise ValueError(
            f"{template!r} matched nothing across {len(candidates)} period(s) "
            f"{start}..{end}. First few misses: {'; '.join(misses[:3])}. "
            "The template is probably wrong — a correct one for a live publisher "
            "resolves for at least the most recent periods."
        )

    found.sort(key=lambda f: (f.period, f.revision))
    log.info(
        "template %s resolved %d of %d period(s), spanning %s..%s",
        template, len(found), len(candidates), found[0].period, found[-1].period,
    )
    if misses:
        log.info("  %d period(s) not published: %s", len(misses), ", ".join(misses[:8]))
    return found


def new_since(
    available: list[DiscoveredFile],
    already_parsed: set[str],
) -> list[DiscoveredFile]:
    """Which discovered files still need parsing.

    Compares on **filename**, not period. A publisher re-releasing a revised
    period ships the same period under a new filename; keying on period would
    treat the revision as already done and keep serving the superseded parse.
    """
    return [f for f in available if f.cache_key not in already_parsed]
