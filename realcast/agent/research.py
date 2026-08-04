"""The research agent: find a country's sources, draft a config, hand it to a human.

Two phases, deliberately separated.

**Phase 1 — research.** Claude searches and reads the web: the national statistics
office, its microdata portal, the aggregator codes that actually resolve. Server-side
`web_search` and `web_fetch` do the work; this module drives the loop.

**Phase 2 — draft.** A second call turns the research into a structured
`ConfigDraft`, which is then validated through `CountryConfig`. Splitting the
phases keeps the searching unconstrained and the output strict; asking for both at
once tends to produce a well-formed config full of plausible codes that 404.

**The LLM never touches the scheduled build.** Discovery runs on demand, a human
reads the diff, and the committed YAML is what the daily job executes. So the
AWS box needs no API key, a model change cannot alter a published series, and
every number in the panel traces to a source a person signed off on.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import anthropic

from realcast.agent.draft import ConfigDraft
from realcast.config import settings
from realcast.economies import Economy
from realcast.schemas import CountryConfig

log = logging.getLogger(__name__)

WEB_SEARCH = {"type": "web_search_20260209", "name": "web_search"}
WEB_FETCH = {"type": "web_fetch_20260209", "name": "web_fetch"}

MAX_TOOL_ROUNDS = 40

SYSTEM = """\
You research official statistical sources for a real-GDP-per-capita nowcast, then \
propose a configuration for one country. A human reviews everything you produce \
before it is used.

THE RULE EVERY SOURCE MUST SATISFY
Every series must be NOMINAL and in LOCAL CURRENCY. The pipeline deflates by the \
consumer price index itself so that GDP and household survey income share one \
price basis.

Never propose a producer-deflated "real", "constant price", "chained", or "volume" \
GDP series. Those are deflated by the GDP deflator — a different basket, which \
carries investment, government and exports and excludes imports. Survey income can \
only ever be CPI-deflated. Bridging a deflator-deflated GDP against a CPI-deflated \
survey measures the gap between two price indices and reports it as economics.

Never propose a series in US dollars. That smuggles an exchange rate into a \
pipeline whose premise is that it has not.

THE FOUR CHANNELS
1. Quarterly nominal GDP, local currency.
2. Annual nominal GDP (the level/trend anchor) plus total population.
3. Household surveys with a DATED income or wage measure — see below.
4. Official monthly nominal wages, where the statistics office publishes one. If \
   none exists, return null. Null is a correct, useful answer; a substituted \
   series that is not a wage is not.

Also needed: a MONTHLY consumer price index. Annual CPI is not sufficient — it \
cannot supply the within-year shape the quarterly and daily series need.

SURVEYS — WHAT COUNTS
Look for the country's OWN surveys, not only what a global catalogue lists. \
National monthly employment surveys and continuous household surveys are \
routinely missed by catalogue-only searches, and they are often the best source.

Take the finest temporal resolution the survey actually publishes:
  - day of interview   -> interview_day    (best case)
  - month of interview -> interview_month  (a PASS, not a reject — most surveys)
  - quarter only       -> interview_quarter (usable, coarse)
  - year only/no date  -> REJECT. Say so and explain why.

For each survey, name what it MEASURES (income vs wages vs consumption — \
consumption is not usable), its period of coverage, its file format, and its \
access tier (open / registration / manual).

ENUMERATE, NEVER GENERATE
Give an `index_url` (a directory listing) and a `file_pattern` regex. Do not \
hard-code a list of per-year filenames, and do not write a pattern that only \
matches one year's convention. Make revision suffixes OPTIONAL in the regex: \
publishers add and drop them without notice, and a pattern that stops matching \
makes whole years invisible while the run still reports success.

VERIFY, DO NOT GUESS
A plausible-looking series code that does not resolve is worse than no code: it \
produces an empty series, which reads downstream as a publication lag. Fetch the \
API URL and confirm it returns observations before proposing the code. If you \
cannot verify something, put it in open_questions rather than asserting it.
"""


@dataclass
class ResearchResult:
    iso3: str
    draft: ConfigDraft | None
    config: CountryConfig | None
    report: str
    searches: int = 0
    fetches: int = 0
    refused: bool = False
    errors: list[str] = field(default_factory=list)


def research_country(economy: Economy, *, extra_guidance: str = "") -> ResearchResult:
    """Research one country and return a validated draft config."""
    client = anthropic.Anthropic()
    model = settings().anthropic_model

    report, counts, refused = _research_phase(client, model, economy, extra_guidance)
    if refused:
        return ResearchResult(
            iso3=economy.iso3,
            draft=None,
            config=None,
            report=report,
            refused=True,
            errors=["the request was declined by safety classifiers"],
            **counts,
        )

    draft, errors = _draft_phase(client, model, economy, report)
    config: CountryConfig | None = None
    if draft is not None:
        try:
            config = draft.to_config()
        except Exception as exc:  # noqa: BLE001
            # The draft failed the real config's invariants. That is the schema
            # doing its job — surface it rather than writing a config that would
            # build a wrong series.
            errors.append(f"draft failed validation: {type(exc).__name__}: {exc}")

    return ResearchResult(
        iso3=economy.iso3,
        draft=draft,
        config=config,
        report=report,
        errors=errors,
        **counts,
    )


def _research_phase(
    client: anthropic.Anthropic,
    model: str,
    economy: Economy,
    extra_guidance: str,
) -> tuple[str, dict[str, int], bool]:
    """Let Claude search and read until it has verified the sources."""
    prompt = f"""\
Research the statistical sources for **{economy.name}** (ISO3 {economy.iso3}, ISO2 \
{economy.iso2}, currency {economy.currency}).

Find and verify:
1. Quarterly NOMINAL GDP in {economy.currency}, with a resolvable series code.
2. Annual nominal GDP and total population.
3. A MONTHLY consumer price index.
4. An official monthly nominal wage series — or establish that none is published.
5. Every household survey with a dated income or wage measure, including the \
   country's own national surveys.

For each, fetch the actual API URL or directory listing and confirm it returns \
data. Report the codes you verified, what you rejected and why, and anything a \
reviewer still needs to check.
{extra_guidance}"""

    messages: list[dict] = [{"role": "user", "content": prompt}]
    searches = fetches = 0

    for _ in range(MAX_TOOL_ROUNDS):
        response = client.beta.messages.create(
            model=model,
            max_tokens=32000,
            system=SYSTEM,
            tools=[WEB_SEARCH, WEB_FETCH],
            thinking={"type": "adaptive"},
            output_config={"effort": "high"},
            # Opus 5's classifiers can decline a request; without a fallback the
            # call simply stops. Routing by refusal category recovers it instead.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=messages,
        )

        if response.stop_reason == "refusal":
            return _text_of(response), {"searches": searches, "fetches": fetches}, True

        for block in response.content:
            if getattr(block, "type", "") == "server_tool_use":
                if block.name == "web_search":
                    searches += 1
                elif block.name == "web_fetch":
                    fetches += 1

        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason == "pause_turn":
            # The server-side tool loop hit its iteration cap. Re-send so it
            # resumes; do not add a "continue" turn, which would derail it.
            continue
        break
    else:
        log.warning("%s: research hit the %d-round cap", economy.iso3, MAX_TOOL_ROUNDS)

    report = "\n\n".join(
        block.text for block in response.content if getattr(block, "type", "") == "text"
    )
    log.info("%s: research done (%d searches, %d fetches)", economy.iso3, searches, fetches)
    return report, {"searches": searches, "fetches": fetches}, False


def _draft_phase(
    client: anthropic.Anthropic,
    model: str,
    economy: Economy,
    report: str,
) -> tuple[ConfigDraft | None, list[str]]:
    """Turn the research report into a structured, schema-constrained draft."""
    try:
        response = client.messages.parse(
            model=model,
            max_tokens=16000,
            system=SYSTEM,
            thinking={"type": "adaptive"},
            output_config={"effort": "high"},
            output_format=ConfigDraft,
            messages=[
                {
                    "role": "user",
                    "content": (
                        f"Turn this research on {economy.name} ({economy.iso3}) into a "
                        f"configuration. Use only codes the research actually verified. "
                        f"Set wage_monthly to null if no official monthly wage series exists. "
                        f"Put anything unverified in open_questions.\n\n"
                        f"--- RESEARCH ---\n{report}"
                    ),
                }
            ],
        )
    except anthropic.APIError as exc:
        return None, [f"draft call failed: {type(exc).__name__}: {exc}"]

    if response.stop_reason == "refusal":
        return None, ["the drafting call was declined"]
    if response.stop_reason == "max_tokens":
        return None, ["the draft was truncated at max_tokens; rerun with a higher limit"]
    return response.parsed_output, []


def _text_of(response) -> str:
    return "\n\n".join(
        block.text for block in response.content if getattr(block, "type", "") == "text"
    )
