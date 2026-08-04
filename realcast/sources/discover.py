"""Enumerate what a publisher *actually serves* right now.

This module exists because of one specific, recurring failure mode: a config
that hard-codes a file list, or a regex tuned to one year's naming convention,
keeps working forever while silently serving stale data. The run reports
"N periods available, N cached, 0 to fetch" and looks perfectly healthy — while
the most recent year of fieldwork was never even *listed*.

Two rules follow, and both are enforced here rather than left to each config:

1. **Enumerate, never generate.** Ask the directory what it has. Generating
   candidate names (``jan25``, ``feb25``, …) breaks on the first month a
   publisher skips, and a 404 then means nothing — you cannot tell "not released"
   from "never existed".
2. **Match loosely on decoration, strictly on period.** Publishers add and drop
   revision suffixes without warning. A pattern must pin down the *period* and
   treat everything around it as optional, or a suffix change makes whole years
   invisible.

`DiscoveredFile` therefore keeps the full filename, not just the period: a
publisher that re-releases a revised period gives it the same period and a new
filename, and a cache keyed on period alone would never re-parse the revision.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from urllib.parse import urljoin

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
    """Return every entry a directory index links to."""
    html = fetch_text(index_url, refresh=refresh, suffix=".html")
    names: list[str] = []
    for href in _HREF.findall(html):
        name = href.rstrip("/").split("/")[-1]
        if name and name not in {"..", "."}:
            names.append(name)
    if not names:
        # Some FTP-over-HTTP listings are plain text, one name per line.
        names = [line.strip().split()[-1] for line in html.splitlines() if line.strip()]
    return list(dict.fromkeys(names))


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

    for name in entries:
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
                url=urljoin(index_url if index_url.endswith("/") else index_url + "/", name),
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


def _period_label(groups: dict[str, str | None]) -> str:
    year = groups.get("y") or groups.get("year") or ""
    month = groups.get("m") or groups.get("month")
    quarter = groups.get("q") or groups.get("quarter")
    if year and quarter:
        return f"{int(year):04d}Q{int(quarter)}"
    if year and month:
        return f"{int(year):04d}-{int(month):02d}"
    if year:
        return f"{int(year):04d}"
    return "unknown"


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
