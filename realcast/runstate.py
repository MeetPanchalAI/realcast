"""Run state, so a fleet build can resume instead of restarting.

The HTTP cache already makes re-fetching cheap, but it does not make re-*work*
cheap: parsing a survey's microdata, raking several thousand windows, and solving
the disaggregation QPs are all recomputed from scratch. On a 40-country fleet with
live surveys, a crash 35 countries in currently costs the whole run.

State is keyed by `(as_of, config digest)`. Both matter:

* **as_of** — a build for a different run date is a different build, so yesterday's
  completions must not be credited to today.
* **config digest** — if a country's config changed, its previous result is stale
  even for the same `as_of`. Keying on the date alone would happily skip a country
  whose sources you just fixed, which is the most confusing possible failure.

Lives under the state directory, which is synced to S3 between scheduled runs — a
checkpoint that does not outlive the container cannot resume anything.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pandas as pd

log = logging.getLogger(__name__)

STATE_VERSION = 1


def config_digest(path: Path) -> str:
    """Digest of a country config's bytes. Changes invalidate its checkpoint."""
    if not path.exists():
        return "absent"
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


@dataclass
class CountryState:
    iso3: str
    status: str                 # "built" | "failed" | "not_configured"
    config_digest: str
    rows: int = 0
    last_date: str = ""
    channels_used: list[str] = field(default_factory=list)
    error: str | None = None
    finished_at: str = ""


class RunState:
    """Per-country completion records for one (as_of) fleet build."""

    def __init__(self, path: Path, as_of: pd.Timestamp) -> None:
        self.path = path
        self.as_of = str(pd.Timestamp(as_of).date())
        self._countries: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            log.warning("run state at %s is corrupt; starting a fresh run", self.path)
            return
        if raw.get("version") != STATE_VERSION or raw.get("as_of") != self.as_of:
            # A different run date or state format is not resumable. Silently
            # reusing it would credit yesterday's work to today's build.
            log.info("run state is for as_of=%s, this run is %s; starting fresh",
                     raw.get("as_of"), self.as_of)
            return
        self._countries = raw.get("countries") or {}

    def should_skip(self, iso3: str, digest: str) -> CountryState | None:
        """A previous successful build for this exact config, or None.

        Only *successful* builds are skipped. A previous failure is retried: the
        cause is usually transient (a rate limit, a brief outage), and refusing to
        retry would make one bad minute permanent for the rest of the day.
        """
        record = self._countries.get(iso3)
        if not record or record.get("status") != "built":
            return None
        if record.get("config_digest") != digest:
            log.info("%s: config changed since its checkpoint; rebuilding", iso3)
            return None
        return CountryState(**record)

    def record(self, state: CountryState) -> None:
        state.finished_at = pd.Timestamp.utcnow().isoformat()
        self._countries[state.iso3] = asdict(state)
        self.save()  # after every country, so a crash loses at most one

    def all_states(self) -> dict[str, CountryState]:
        return {k: CountryState(**v) for k, v in self._countries.items()}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": STATE_VERSION,
            "as_of": self.as_of,
            "updated_at": pd.Timestamp.utcnow().isoformat(),
            "countries": self._countries,
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(self.path)

    def clear(self, only: list[str] | None = None) -> None:
        """Drop checkpoints. With `only`, drop just those countries.

        Scoping matters: `--restart --only BRA` means "rebuild Brazil", not "forget
        that the other 39 were built". Clearing everything would make a targeted
        rebuild drop the rest of the fleet out of the published panel.
        """
        if only is None:
            self._countries = {}
            self.path.unlink(missing_ok=True)
            return
        for iso3 in only:
            self._countries.pop(iso3.upper(), None)
        self.save()

    @property
    def resumed(self) -> int:
        return sum(1 for r in self._countries.values() if r.get("status") == "built")
