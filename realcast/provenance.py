"""Vintage tracking, revision detection, and the fetch log.

Three things a research pipeline needs and most do not have:

**Vintage.** A number without a release date is not reproducible. Statistical
agencies revise, and a revision is *not* an error — it is a new vintage of the
same series. Without recording which vintage produced a figure, a revision and a
bug in your own code look identical after the fact.

Two dates are captured because they are different questions. `source_updated` is
when the agency itself last changed the series. `harvested_at` is when the
aggregator (DBnomics) pulled it. A stale harvest of a fresh release is a real and
otherwise invisible failure: the source has newer data, and you are serving old
numbers that carry the *source's* apparently-current name.

**Revision detection.** `values_digest` hashes the actual observations, so a
revision that keeps the same period range and the same reported release date is
still caught. That happens — silent restatements are common in national accounts.

**Fetch log.** An append-only record of every request attempted, not only those
that succeeded, archived next to the outputs. "What did it try?" is unanswerable
from a log that only records successes, and unanswerable from stderr that was
never written down.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pandas as pd

log = logging.getLogger(__name__)


# --------------------------------------------------------------------------
# Vintage
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Vintage:
    """When a series was released, and a digest of what it contained."""

    code: str
    provider: str
    source_updated: str | None = None   # the agency's own release date
    harvested_at: str | None = None     # when the aggregator indexed it
    retrieved_at: str | None = None     # when *this* run fetched it
    observations: int = 0
    first_period: str = ""
    last_period: str = ""
    values_digest: str = ""
    source_url: str = ""

    @classmethod
    def of(
        cls,
        series: pd.Series,
        *,
        code: str,
        provider: str,
        source_updated: str | None = None,
        harvested_at: str | None = None,
        source_url: str = "",
        retrieved_at: pd.Timestamp | None = None,
    ) -> Vintage:
        clean = series.dropna()
        digest = hashlib.sha256(
            "|".join(f"{i}:{v!r}" for i, v in clean.items()).encode()
        ).hexdigest()[:20]
        stamp = retrieved_at or pd.Timestamp.utcnow()
        return cls(
            code=code,
            provider=provider,
            source_updated=source_updated,
            harvested_at=harvested_at,
            retrieved_at=stamp.isoformat(),
            observations=int(len(clean)),
            first_period=str(clean.index[0]) if len(clean) else "",
            last_period=str(clean.index[-1]) if len(clean) else "",
            values_digest=digest,
            source_url=source_url,
        )

    def to_dict(self) -> dict:
        return asdict(self)

    def describe_change(self, previous: Vintage | None) -> dict | None:
        """What changed since `previous`. None if nothing did.

        Distinguishes the three cases that matter and look alike in a bare diff:
        *extended* (new periods appended, history untouched — the ordinary case),
        *revised* (history restated), and *shortened* (periods withdrawn, which is
        rare and usually means something is wrong upstream).
        """
        if previous is None:
            return None
        if previous.values_digest == self.values_digest:
            return None

        kind = "revised"
        if self.last_period > previous.last_period and self.observations > previous.observations:
            kind = "extended"
        if self.observations < previous.observations:
            kind = "shortened"

        return {
            "code": self.code,
            "change": kind,
            "observations": f"{previous.observations} -> {self.observations}",
            "last_period": f"{previous.last_period} -> {self.last_period}",
            "source_updated": f"{previous.source_updated} -> {self.source_updated}",
            "digest": f"{previous.values_digest} -> {self.values_digest}",
            # An unchanged release date with changed values is the interesting
            # case: the agency restated without announcing a new vintage.
            "silent_restatement": (
                kind != "extended" and previous.source_updated == self.source_updated
            ),
        }


class VintageStore:
    """Persists the vintage of every series, so revisions are detectable.

    Lives under the state directory, which is synced to S3 between scheduled runs
    — a store that does not survive the run cannot detect anything.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._data: dict[str, dict] = {}
        if path.exists():
            try:
                self._data = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                log.warning("vintage store at %s is corrupt; starting fresh", path)
                self._data = {}

    def previous(self, code: str) -> Vintage | None:
        raw = self._data.get(code)
        return Vintage(**raw) if raw else None

    def record(self, vintage: Vintage) -> dict | None:
        """Store `vintage`, returning a change description if it differs."""
        change = vintage.describe_change(self.previous(vintage.code))
        self._data[vintage.code] = vintage.to_dict()
        return change

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(self.path)


# --------------------------------------------------------------------------
# Fetch log
# --------------------------------------------------------------------------

@dataclass
class FetchAttempt:
    url: str
    outcome: str            # "cache_hit" | "ok" | "retry" | "failed"
    status: int | None = None
    attempt: int = 1
    bytes_: int = 0
    seconds: float = 0.0
    error: str = ""
    at: str = field(default_factory=lambda: pd.Timestamp.utcnow().isoformat())


class FetchLog:
    """Append-only log of every request attempted, successful or not.

    Thread-safe because nothing here should be the reason a parallel fetch layer
    cannot be added later.
    """

    def __init__(self) -> None:
        self._attempts: list[FetchAttempt] = []
        self._lock = threading.Lock()

    def record(self, attempt: FetchAttempt) -> None:
        with self._lock:
            self._attempts.append(attempt)

    @property
    def attempts(self) -> list[FetchAttempt]:
        with self._lock:
            return list(self._attempts)

    def summary(self) -> dict:
        attempts = self.attempts
        by_outcome: dict[str, int] = {}
        for a in attempts:
            by_outcome[a.outcome] = by_outcome.get(a.outcome, 0) + 1
        return {
            "requests_attempted": len(attempts),
            "by_outcome": by_outcome,
            "distinct_urls": len({a.url for a in attempts}),
            "bytes_downloaded": sum(a.bytes_ for a in attempts),
            "retries": sum(1 for a in attempts if a.outcome == "retry"),
            "failures": [
                {"url": a.url, "status": a.status, "error": a.error}
                for a in attempts
                if a.outcome == "failed"
            ],
        }

    def write_jsonl(self, path: Path) -> None:
        """Archive the log next to the outputs, not just to stderr."""
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            for a in self.attempts:
                row = asdict(a)
                row["bytes"] = row.pop("bytes_")
                fh.write(json.dumps(row) + "\n")

    def reset(self) -> None:
        with self._lock:
            self._attempts.clear()


# One log per process. The scheduled build is single-threaded per country, and a
# module-level log keeps the fetch layer from having to thread a handle through
# every call site.
FETCH_LOG = FetchLog()


def hosts_referenced(*urls: str) -> list[str]:
    """The distinct hosts a set of URLs touches — reported so the reach is legible."""
    hosts = set()
    for url in urls:
        if "//" in url:
            hosts.add(url.split("/")[2].lower())
    return sorted(hosts)
