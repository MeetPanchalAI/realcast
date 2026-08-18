"""Research every unconfigured economy, then build it.

Sequential on purpose. Bedrock throttles on burstiness rather than volume, and an
agentic loop is already bursty within one country; running several concurrently is
the reliable way to trip the rate limit and lose a whole batch. A pause between
countries costs minutes and buys a batch that finishes.

Each country is independent: a failure is recorded and the batch continues, because
one statistics office's quirk should not cost the other thirty-four.

Two modes, because the default one has nothing left to do:

* no arguments — research every economy that has no config yet.
* ``--surveys`` — revisit the configs whose ``surveys:`` list is empty. Those were
  written before the survey tools existed, so their emptiness records a missing
  capability rather than a missing survey. This mode writes each result to
  ``<iso3>.candidate.yaml`` and leaves the committed config untouched: the existing
  macro channels are known to build, and a re-run must not be able to regress them.
  Read the diff, then promote by hand.
"""

from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import yaml                                                   # noqa: E402

from realcast.agent import research_country, resolve          # noqa: E402
from realcast.config import COUNTRY_CONFIG_DIR                # noqa: E402
from realcast.economies import ECONOMIES                      # noqa: E402
from realcast.pipeline import run_country                     # noqa: E402

BETWEEN_COUNTRIES_SECONDS = 8.0
RESULTS = Path(__file__).resolve().parent.parent / "outputs" / "research_batch.json"

SURVEY_GUIDANCE = """
This country already has verified macro channels, committed and building. Keep them \
unless a probe shows one is wrong. The reason you are being run again is channel 3: its \
`surveys` list is empty because the survey tools did not exist when it was written, so \
that emptiness records nothing about whether a survey is fetchable.

Spend your rounds on the survey pass. Establish, with tools rather than recollection, \
either a working survey config or exactly which of the four refusals applies — listing \
does not resolve, registration or licence required, only aggregate tables published, or \
fieldwork not dated finer than the year. Name the sources you tested either way.
"""

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(message)s",
    datefmt="%H:%M:%S",
    stream=sys.stdout,
)
log = logging.getLogger("batch")
for noisy in ("httpx", "anthropic", "urllib3", "realcast.validate"):
    logging.getLogger(noisy).setLevel(logging.WARNING)


def _has_empty_surveys(path: Path) -> bool:
    """True when a committed config exists and declares no survey."""
    try:
        config = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001 — an unreadable config is a separate problem
        return False
    return not config.get("surveys")


def main() -> int:
    args = sys.argv[1:]
    surveys_mode = "--surveys" in args
    # Any bare argument is an ISO3 filter, so one country can be tried before
    # committing to the whole fleet.
    only = {a.upper() for a in args if not a.startswith("-")}
    provider = resolve()
    log.info("provider %s, model %s", provider.name, provider.model)
    if not provider.supports_web_search and not provider.needs_harness_search:
        log.warning(
            "%s hosts no web search, and EXA_API_KEY is unset — so microdata directory "
            "URLs have to be proposed from the model's own knowledge and tested with "
            "list_files. Set EXA_API_KEY, or REALCAST_PROVIDER=anthropic (or =aws) for "
            "a provider with hosted search.",
            provider.name,
        )

    if surveys_mode:
        targets = [
            e for e in ECONOMIES
            if _has_empty_surveys(COUNTRY_CONFIG_DIR / f"{e.iso3.lower()}.yaml")
        ]
        log.info("%d configured economy(ies) with an empty surveys list", len(targets))
        log.info("writing candidates only — committed configs are left alone")
    else:
        targets = [
            e for e in ECONOMIES
            if not (COUNTRY_CONFIG_DIR / f"{e.iso3.lower()}.yaml").exists()
        ]
        log.info("%d economy(ies) without a config", len(targets))

    if only:
        targets = [e for e in targets if e.iso3 in only]
        log.info("filtered to %s", ", ".join(e.iso3 for e in targets) or "nothing")

    results: list[dict] = []
    for index, economy in enumerate(targets, start=1):
        log.info("[%d/%d] %s (%s)", index, len(targets), economy.name, economy.iso3)
        record: dict = {"iso3": economy.iso3, "name": economy.name}

        try:
            research = research_country(
                economy,
                provider=provider,
                extra_guidance=SURVEY_GUIDANCE if surveys_mode else "",
            )
            record |= {
                "rounds": research.rounds,
                "tool_calls": research.tool_calls,
                "probes": research.probes,
                "research_errors": research.errors,
                "open_questions": (
                    research.draft.open_questions if research.draft else []
                ),
            }

            if research.config is None:
                record["status"] = "no_config"
                log.warning("  no config: %s", "; ".join(research.errors) or "unknown")
            elif surveys_mode:
                # Candidate only. Promoting it is a human decision, because the
                # committed config's macro channels are already known to build.
                path = COUNTRY_CONFIG_DIR / f"{economy.iso3.lower()}.candidate.yaml"
                research.config.dump(path)
                notes = COUNTRY_CONFIG_DIR / f"{economy.iso3.lower()}_survey_research.md"
                notes.write_text(research.report, encoding="utf-8")
                surveys = research.config.surveys or []
                record |= {
                    "status": "candidate",
                    "surveys_found": len(surveys),
                    "survey_names": [s.name for s in surveys],
                }
                if surveys:
                    log.info(
                        "  SURVEY %s -> %s (%s)",
                        economy.iso3, len(surveys), ", ".join(s.name for s in surveys),
                    )
                else:
                    log.info("  no survey for %s; see open_questions", economy.iso3)
            else:
                path = COUNTRY_CONFIG_DIR / f"{economy.iso3.lower()}.yaml"
                research.config.dump(path)
                notes = COUNTRY_CONFIG_DIR / f"{economy.iso3.lower()}_research.md"
                notes.write_text(research.report, encoding="utf-8")

                # A config that does not build is not a config. Verified immediately
                # so the batch reports what actually works, not what was drafted.
                built = run_country(economy.iso3)
                if built.ok and built.nowcast is not None:
                    record |= {
                        "status": "built",
                        "latest": float(built.nowcast.series.iloc[-1]),
                        "last_date": str(built.nowcast.series.index[-1].date()),
                        "rows": int(len(built.nowcast.series)),
                        "wage_channel": bool(research.config.wage_monthly),
                    }
                    log.info(
                        "  BUILT  %s %s %s (%s)",
                        economy.iso3,
                        format(record["latest"], ",.0f"),
                        economy.currency,
                        record["last_date"],
                    )
                else:
                    record |= {"status": "config_built_but_pipeline_failed", "error": built.error}
                    log.error("  config drafted but build failed: %s", built.error)
        except Exception as exc:  # noqa: BLE001
            record |= {"status": "exception", "error": f"{type(exc).__name__}: {exc}"}
            log.exception("  %s raised", economy.iso3)

        results.append(record)
        RESULTS.parent.mkdir(parents=True, exist_ok=True)
        RESULTS.write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")
        time.sleep(BETWEEN_COUNTRIES_SECONDS)

    log.info("=" * 62)
    if surveys_mode:
        # Report the survey outcome per country, and separate "found nothing" from
        # "could not run" — collapsing the two is how the empty configs got here.
        with_survey = [r for r in results if r.get("surveys_found")]
        log.info(
            "%d of %d attempted found a fetchable survey; candidates written to "
            "configs/countries/*.candidate.yaml for review",
            len(with_survey), len(results),
        )
        for record in results:
            log.info(
                "  %-4s %-12s %s",
                record["iso3"],
                record.get("status"),
                ", ".join(record.get("survey_names") or [])
                or record.get("error")
                or "; ".join(record.get("open_questions") or [])[:120]
                or "no survey, no reason recorded",
            )
    else:
        built = [r for r in results if r.get("status") == "built"]
        log.info("built %d of %d attempted", len(built), len(results))
        for record in results:
            if record.get("status") != "built":
                log.info(
                    "  %-4s %-28s %s",
                    record["iso3"], record.get("status"), record.get("error", ""),
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
