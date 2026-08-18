"""Fleet-wide survey discovery: research every economy, not one at a time.

Discovery used to be a per-country command a person ran by hand, which is why
three of forty economies had ever been looked at and the other thirty-seven
carried an empty `surveys:` list that recorded nothing. A capability nobody can
run across the fleet is a capability the fleet does not have.

Two kinds of work, decided per country rather than by the caller:

* **no config at all** — full research. Nine economies (China among them) have
  never been researched, so they cannot appear in the panel whatever else runs.
* **config but no catalog** — the survey pass only. Macro channels already build
  and must not be put at risk by a re-run, so results are written as candidates.

**Resumable, because it will be interrupted.** Forty countries at five to fifteen
minutes each is hours, and a run that loses everything to one timeout is a run
nobody starts twice. Progress is checkpointed after each country and a re-invocation
skips what is already done.

**Nothing is committed.** Every result is a `.candidate.yaml` for a human to read
against the committed config. The scheduled build is untouched by this module.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from realcast.agent import research_country, resolve
from realcast.config import COUNTRY_CONFIG_DIR, settings
from realcast.economies import ECONOMIES, Economy

log = logging.getLogger(__name__)

# Bedrock throttles on burstiness rather than volume, and an agentic loop is
# already bursty inside one country. A pause between countries costs minutes and
# buys a run that finishes.
BETWEEN_COUNTRIES_SECONDS = 8.0

SURVEY_GUIDANCE = """
This country already has verified macro channels, committed and building. Keep them \
unless a probe shows one is wrong. You are being run again for channel 3 and for the \
survey catalog.

Spend your rounds on the survey pass. Establish, with tools rather than recollection, \
what household surveys this country publishes, which can be downloaded unattended, and \
exactly what a human must do for the rest. Fill `survey_catalog` for every survey you \
find — including the ones this pipeline cannot use.
"""


@dataclass
class DiscoveryState:
    """What has been attempted, so a re-run resumes instead of restarting."""

    path: Path
    done: dict[str, dict] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> DiscoveryState:
        if path.exists():
            try:
                return cls(path=path, done=json.loads(path.read_text(encoding="utf-8")))
            except Exception:  # noqa: BLE001 — a corrupt checkpoint must not block a re-run
                log.warning("could not read checkpoint %s; starting fresh", path)
        return cls(path=path)

    def record(self, iso3: str, record: dict) -> None:
        self.done[iso3] = record
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.done, indent=2, default=str), encoding="utf-8")


def _has_catalog(path: Path) -> bool:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return False
    return bool(raw.get("survey_catalog"))


def targets(only: set[str] | None = None, *, rescan: bool = False) -> list[tuple[Economy, str]]:
    """Which economies need work, and which kind.

    Returns (economy, mode) where mode is 'research' for an economy with no config
    at all, or 'surveys' for one whose config carries no catalog yet.
    """
    out: list[tuple[Economy, str]] = []
    for economy in ECONOMIES:
        if only and economy.iso3 not in only:
            continue
        path = COUNTRY_CONFIG_DIR / f"{economy.iso3.lower()}.yaml"
        if not path.exists():
            out.append((economy, "research"))
        elif rescan or not _has_catalog(path):
            out.append((economy, "surveys"))
    return out


def run(
    only: set[str] | None = None,
    *,
    rescan: bool = False,
    resume: bool = True,
    limit: int | None = None,
) -> dict:
    """Research every economy that needs it. Returns a summary."""
    # The SDK's own DEBUG logging dumps every request body — on a forty-country run
    # that is megabytes of noise burying the one line per country that matters.
    for noisy in ("anthropic", "httpx", "httpcore", "urllib3", "botocore", "boto3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    provider = resolve()
    log.info("provider %s, model %s", provider.name, provider.model)
    if not provider.supports_web_search and not provider.needs_harness_search:
        log.warning(
            "no search on this provider — microdata URLs will come from the model's own "
            "recollection. Set EXA_API_KEY, or REALCAST_PROVIDER=anthropic."
        )

    state = DiscoveryState.load(settings().output_dir / "discovery_state.json")
    queue = targets(only, rescan=rescan)
    if resume:
        queue = [(e, m) for e, m in queue if e.iso3 not in state.done]
    if limit:
        queue = queue[:limit]

    log.info(
        "%d economy(ies) to discover (%d already done, skipping)",
        len(queue), len(state.done),
    )
    for economy, mode in queue:
        log.info("  %s (%s) — %s", economy.iso3, economy.name, mode)

    for index, (economy, mode) in enumerate(queue, start=1):
        log.info("=" * 62)
        log.info("[%d/%d] %s (%s) — %s pass", index, len(queue), economy.name, economy.iso3, mode)
        record: dict = {"iso3": economy.iso3, "name": economy.name, "mode": mode}
        started = time.monotonic()

        try:
            result = research_country(
                economy,
                provider=provider,
                extra_guidance=SURVEY_GUIDANCE if mode == "surveys" else "",
            )
            record |= {
                "rounds": result.rounds,
                "tool_calls": result.tool_calls,
                "errors": result.errors,
                "open_questions": result.draft.open_questions if result.draft else [],
            }
            if result.config is None:
                record["status"] = "no_config"
                log.warning("  no config: %s", "; ".join(result.errors) or "unknown")
            else:
                # Always a candidate, never the committed file. A country whose macro
                # channels already build must not be able to regress because a survey
                # re-run went sideways.
                path = COUNTRY_CONFIG_DIR / f"{economy.iso3.lower()}.candidate.yaml"
                result.config.dump(path)
                (COUNTRY_CONFIG_DIR / f"{economy.iso3.lower()}_research.md").write_text(
                    result.report, encoding="utf-8"
                )
                catalog = result.config.survey_catalog
                record |= {
                    "status": "candidate",
                    "surveys_wired": len(result.config.surveys),
                    "catalog_entries": len(catalog),
                    "auto_downloadable": sum(1 for r in catalog if not r.needs_human),
                    "needs_human": sum(1 for r in catalog if r.needs_human),
                    "survey_names": [r.name for r in catalog],
                }
                log.info(
                    "  %s: %d catalogued (%d auto, %d need a human), %d wired",
                    economy.iso3, len(catalog),
                    record["auto_downloadable"], record["needs_human"],
                    record["surveys_wired"],
                )
        except Exception as exc:  # noqa: BLE001 — one country must not end the run
            record |= {"status": "exception", "error": f"{type(exc).__name__}: {exc}"}
            log.exception("  %s raised", economy.iso3)

        record["seconds"] = round(time.monotonic() - started, 1)
        state.record(economy.iso3, record)
        time.sleep(BETWEEN_COUNTRIES_SECONDS)

    done = list(state.done.values())
    summary = {
        "attempted": len(done),
        "with_a_catalog": sum(1 for r in done if r.get("catalog_entries")),
        "surveys_found": sum(r.get("catalog_entries", 0) for r in done),
        "auto_downloadable": sum(r.get("auto_downloadable", 0) for r in done),
        "needs_human": sum(r.get("needs_human", 0) for r in done),
        "failed": [r["iso3"] for r in done if r.get("status") in ("no_config", "exception")],
    }
    log.info("=" * 62)
    log.info(
        "%d economy(ies) attempted; %d surveys found, %d auto-downloadable, %d need a human",
        summary["attempted"], summary["surveys_found"],
        summary["auto_downloadable"], summary["needs_human"],
    )
    if summary["failed"]:
        log.warning("no config produced for: %s", ", ".join(summary["failed"]))
    return summary
