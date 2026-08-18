"""The research agent: discover a country's sources, verify them, draft a config.

**The model proposes; the harness verifies.** The agent has no web access. What it
has is `enumerate_series` (ask DBnomics what exists) and `probe_series` (fetch a
candidate and see what it really contains), both executed by this repo's own fetch
layer. A code that does not resolve cannot reach a config, because the only route
into one is through a probe that either returns observations or an error.

That constraint came from Bedrock, which has no server-side web search, and it made
the design better. With model-side search the only record of a verification is the
model's account of it; here every check is a logged HTTP request in
`fetch_log.jsonl`, identical to the ones the deterministic build makes.

The loop is written by hand rather than using the SDK's tool runner: the Bedrock
client does not support it, and a manual loop is where the pacing and throttle
handling that Bedrock needs has to live anyway.

**No LLM touches the scheduled build.** This runs on demand, a human reads the
diff, and the committed YAML is what the daily job executes.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field

import anthropic

from realcast.agent import tools as harness_tools
from realcast.agent.draft import ConfigDraft
from realcast.agent.provider import Provider, explain_permission_denied, resolve
from realcast.economies import Economy
from realcast.schemas import CountryConfig

log = logging.getLogger(__name__)

# Macro discovery alone has taken 22 rounds (Australia, hunting a monthly CPI that
# does not exist). The survey pass adds a listing, a period match, an archive
# inspection and often a layout parse on top of that, so a 40-round cap made
# surveys the thing that got dropped when the budget ran out.
MAX_ROUNDS = 70
MAX_THROTTLE_RETRIES = 6

EMIT_TOOL = {
    "name": "emit_config",
    "description": (
        "Emit the finished configuration. Call this exactly once, at the end, and only "
        "with codes you have successfully probed. Every series code here must have "
        "returned observations from probe_series."
    ),
    "input_schema": ConfigDraft.model_json_schema(),
}

SYSTEM = """\
You research official statistical sources for a real-GDP-per-capita nowcast and \
propose a configuration for one country. A human reviews everything you produce.

NOTHING IS REAL UNTIL A TOOL RETURNS IT. Your own recollection of a series code or a \
download URL is a hypothesis; only these tools settle it.

Macro series (DBnomics and World Bank, fetched by this repo's own fetch layer):
  - enumerate_series: ask what a dataset actually publishes for a country. Use this
    FIRST. Never construct a code from memory and hope.
  - probe_series: fetch a candidate and see its real content, units and dates.
  - list_datasets / list_providers: find which datasets and agencies exist.
  - search_series: full-text search across every provider at once.

Survey microdata (a statistics office's own portal, not an aggregator):
  - list_files: enumerate what a directory actually serves, and match periods.
  - probe_template: verify a CONSTRUCTED URL across a period range, for publishers
    that serve files but no directory listing at all.
  - inspect_archive: read an archive's members and column names over range requests.
  - parse_layout: turn a SAS/Stata input statement into a fixed-width column_spec.

Verification:
  - dry_run_config: build a candidate through the real pipeline.

If web_search appears in your tool list, USE IT to locate the microdata directory \
rather than recalling a URL — a remembered path that 404s and a genuinely missing \
survey are indistinguishable in the result, and that confusion is why countries have \
been written off. Search tells you where to look; the harness tools decide what is \
actually there, so hand every URL it returns to list_files, probe_template or \
inspect_archive. If web_search is absent, this provider has none — propose a \
directory URL from what you know of the agency, let the harness confirm or refute it, \
and say in open_questions that you were working without search.

A code you did not successfully probe MUST NOT appear in your config. An unverified \
code produces an empty series, which downstream reads as a publication lag rather \
than an error — worse than proposing nothing. The same rule binds a survey: no \
index_url that list_files has not listed.

THE RULE EVERY SOURCE MUST SATISFY
Every series must be NOMINAL and in LOCAL CURRENCY. The pipeline deflates by the \
consumer price index itself so GDP and household survey income share one price basis.

Never propose a producer-deflated series — "real", "constant price", "chained", \
"volume", or a code containing _R_. Those are deflated by the GDP deflator, a \
different basket from the CPI. Bridging one against a CPI-deflated survey measures \
the gap between two price indices and reports it as economics. probe_series warns \
you when a series looks like this; heed the warning.

Never propose a US dollar series. That introduces an exchange rate into a pipeline \
whose premise is that it has not.

WHAT TO FIND
1. Quarterly NOMINAL GDP in local currency. In IMF/IFS this is usually
   Q.<iso2>.NGDP_SA_XDC (seasonally adjusted) or Q.<iso2>.NGDP_NSA_XDC. Verify which
   exists — do not assume.
2. Annual nominal GDP: worldbank NY.GDP.MKTP.CN (note .CN, not .CD which is USD).
3. Population: worldbank SP.POP.TOTL.
4. A MONTHLY consumer price index. In IMF/IFS usually M.<iso2>.PCPI_IX. Monthly is
   required — annual CPI cannot supply the within-year shape.
5. An official monthly NOMINAL WAGE in local currency, if one exists. Search with
   enumerate_series using contains='WAGE' or 'EARN'. If nothing suitable is
   published, set wage_monthly to null. Null is a correct and useful answer; a
   substituted series that is not a wage is not. A unit-labour-cost index is NOT a
   wage. An index (unit 'index') is NOT a wage level in local currency.

UNITS
Infer the unit from the magnitude probe_series reports. A top-40 economy's annual \
nominal GDP is around 1e12 in plain local currency; if the series reports ~1e6-1e7 \
for a quarter it is in MILLIONS (lcu_millions). Getting this wrong by 1e6 produces \
a real level that is wrong by 1e6 and nothing downstream can detect it.

SURVEYS — channel 3. THIS PASS IS NOT OPTIONAL
Do not call emit_config having made no survey tool call. Every config written so far \
carries `surveys: []` because this pass was skipped, not because no survey exists — so \
an empty list is only believable once a tool has failed to find something.

TWO OUTPUTS, NOT ONE. `surveys` is what the pipeline runs: at most one or two, the \
ones that actually parse into a sub-annual series. `survey_catalog` is EVERY survey the \
country publishes, and it is the more important of the two for a reader.

Find them ALL before you configure any. A country typically has several: a continuous \
labour-force survey, an expenditure survey run every few years, a legacy series under an \
older methodology, sometimes a university or ministry survey. Search for them by name. \
Then, for each, record a catalog entry — including the ones this pipeline cannot touch:

  - access: 'auto' ONLY if one of your tools actually fetched a file. probe_template
    returning zip magic bytes, or inspect_archive listing members, is proof; a search
    result saying "freely available" is not. Everything else is 'scrape_required',
    'registration', 'request', 'no_microdata' or 'unknown'.
  - human_action: the exact steps, when access is not 'auto'. Which page, which form,
    which dropdown, who to email. Specific enough that nobody has to research it again.
  - evidence: which tool call proved 'auto'.
  - date_granularity: what a RECORD carries, from the record layout — not how often the
    survey runs. A quarterly survey usually dates records only to the quarter. Use
    'wave' when a round has no date variable at all.
  - rounds: how many distinct dated rounds exist. Under 10 is flagged sparse.
  - configured + not_configured_reason: whether it is also in `surveys`, and if not, why.

A catalog entry costs one line and settles a question permanently. Leaving a real \
survey out because this pipeline cannot use it is the single failure this section \
exists to prevent.

Household survey microdata is NOT a time series and is not in DBnomics. It is \
record-level files on the national statistics office's own portal — one row per \
household, with a weight and an interview date. Two things that are NOT it, and both \
are easy to mistake for it:
  - Aggregate data cubes (.xlsx tables of quintiles, means, distributions) published
    alongside a survey release. They are the survey's OUTPUT, already collapsed. The
    pipeline rakes and windows records; it cannot use a table of averages.
  - A survey run less often than yearly, or dated only to a year. The channel exists
    to carry the series past the national accounts, which needs a within-year date.

Work it in this order:

  1. list_files on a candidate microdata directory URL. Get the URL from web_search if
     you have it; otherwise propose one from what you know of the agency. Either way it
     is a hypothesis, and list_files either resolves it or does not. A failed listing is
     a fine answer; an invented URL in a config is not.
  2. list_files again WITH a period pattern, to confirm periods are enumerable. Make \
     any revision suffix OPTIONAL in the regex.
  2a. If that listing returns SUBDIRECTORIES rather than archives — year folders like
     2012/, 2013/ — do NOT pick one and move on. Point index_url at the PARENT and set
     subdir_pattern to match the child names (r'^\\d{4}$'). Naming a single year
     enumerates that year and reports success: Brazil's config listed 4 of 57 quarters
     that way, and nothing downstream could tell.
  2b. IF AND ONLY IF the publisher serves no listing anywhere — the signature is every
     URL on the site returning the same page, whatever you ask for — switch to
     probe_template. Confirm ONE archive with inspect_archive first, so the filename
     convention comes from a file you have actually opened; generalise it into a
     template; then probe_template over the full range. Report what it returns,
     including the misses. Set url_template + period_start + period_end in the config
     and leave index_url empty. This route is NOT a shortcut past a listing that works:
     a listing sees renamings and new periods a template cannot, so use it whenever
     one exists.
  3. inspect_archive on one period, to learn the format and the column names.
  4. If it reports fixed-width with no header, list_files the documentation directory, \
     then parse_layout on its input_*.sas to get column_spec.
  5. Record income_basis, income_unit and reference_period from the survey's own \
     documentation. "unknown" is acceptable; a guess is not — these change the \
     number by 20-30%.
  6. CHECK WHAT ONE ROW IS. The loader reads the LARGEST member of an archive, which
     is almost always the person-level file — one row per household MEMBER, not per
     household. A household-total income column (Argentina's ITF, "total family
     income") repeats on every member's row, so large households are counted once per
     person and the result is biased upward: measured at +12.5% for Argentina's EPH.
     On a person-level file prefer the PER-CAPITA household income column (EPH's
     IPCF) with the matching household-income weight. That is the right unit for this
     pipeline anyway — the target is GDP per capita, so persons are the unit of
     account — and it carries no size bias, being per-person by construction. Set
     income_unit to per_capita when you do this. If only a household total exists,
     say so in open_questions and name the size bias.

A survey needs a date finer than the year. Day-of-interview is best, month is a \
PASS, quarter is usable, year-only is a reject.

Leave `surveys` empty only when a tool has actually refused: the portal needs \
registration or a licence click-through, the only files are aggregate tables, or the \
fieldwork is not dated finer than the year. Record which of those it was as that \
survey's `not_configured_reason` — an empty `surveys` list alongside a populated \
`survey_catalog` is a perfectly good outcome, and a far more useful one than silence.

`survey_catalog` may NEVER be empty for a country that publishes any household survey \
at all. If you configured nothing AND catalogued nothing, you have not done this pass.

"The directory listing does not resolve" is NOT on that list any more. It used to be, \
and it was wrong: Argentina's EPH is open, quarterly and fully fetchable, and was \
dropped for exactly that reason. If the files are there and only the index is missing, \
that is what probe_template is for.

BEFORE YOU FINISH
Call dry_run_config on your candidate. It runs the real pipeline and catches what \
probing cannot: a unit wrong by 1e6, a CPI that cannot be rebased onto the base \
year, a coverage gap between channels. Fix what it reports, then emit_config.

WHEN DONE
Call emit_config exactly once. Put anything you could not verify in open_questions, \
and record in research_notes which codes you probed and what you rejected.
"""


@dataclass
class ResearchResult:
    iso3: str
    draft: ConfigDraft | None
    config: CountryConfig | None
    report: str
    provider: str = ""
    model: str = ""
    tool_calls: int = 0
    probes: int = 0
    rounds: int = 0
    errors: list[str] = field(default_factory=list)


def research_country(
    economy: Economy,
    *,
    extra_guidance: str = "",
    provider: Provider | None = None,
) -> ResearchResult:
    """Research one country and return a validated draft config."""
    provider = provider or resolve()
    result = ResearchResult(
        iso3=economy.iso3, draft=None, config=None, report="",
        provider=provider.name, model=provider.model,
    )

    prompt = f"""\
Research the statistical sources for {economy.name} (ISO3 {economy.iso3}, ISO2 \
{economy.iso2}, currency {economy.currency}).

Start by enumerating IMF/IFS for {economy.iso2} at quarterly and monthly frequency to \
find nominal GDP and the CPI. Probe every candidate before proposing it. Then check \
whether an official monthly nominal wage series exists.

Then do the survey pass for {economy.name}. Find EVERY household, income and \
labour-force survey the country publishes — not just the first usable one — and for each \
establish whether its record-level microdata can be fetched unattended, or what a human \
would have to do instead. Record all of them in `survey_catalog`; wire the one or two \
that actually parse into `surveys`. Do not skip this and do not shorten it because the \
macro channels took a while — an unexamined `survey_catalog: []` is the failure this run \
exists to fix.

Then call emit_config.
{extra_guidance}"""

    messages: list[dict] = [{"role": "user", "content": prompt}]
    # Server-side tools first: they are constant per provider, so keeping them ahead of
    # the harness schemas leaves the cached prefix stable across countries.
    server_tools = provider.server_tools()
    search_tools = list(server_tools)
    if provider.needs_harness_search:
        search_tools.append(harness_tools.HARNESS_SEARCH_SCHEMA)
    tool_schemas = [*search_tools, *harness_tools.TOOL_SCHEMAS, EMIT_TOOL]
    if server_tools:
        log.info("  web search and web fetch are available on this provider")
    elif provider.needs_harness_search:
        log.info("  no hosted search on this provider; using harness-side Exa search")
    else:
        log.warning(
            "  no search of any kind on this provider — microdata URLs must come from "
            "the model's own recollection. Set EXA_API_KEY, or REALCAST_PROVIDER=anthropic."
        )
    texts: list[str] = []
    # Held separately from `result.errors` so a successful retry can discard them.
    draft_errors: list[str] = []

    for round_index in range(1, MAX_ROUNDS + 1):
        result.rounds = round_index
        _compact(messages)
        response = _call(provider, messages, tool_schemas, result)
        if response is None:
            break

        for block in response.content:
            if getattr(block, "type", "") == "text" and block.text.strip():
                texts.append(block.text)

        if response.stop_reason == "refusal":
            result.errors.append("the request was declined by safety classifiers")
            break

        tool_uses = [b for b in response.content if getattr(b, "type", "") == "tool_use"]
        if not tool_uses:
            if response.stop_reason == "pause_turn":
                # A server-side tool hit its per-turn iteration cap. It ran on
                # Anthropic's side, so there is no tool result to supply — resuming is a
                # bare re-send with the paused turn appended. Without this the loop
                # reads "no tool calls" as "finished" and ends a search mid-flight,
                # which looks identical to a country that simply has no survey.
                messages.append({"role": "assistant", "content": response.content})
                continue
            break

        messages.append({"role": "assistant", "content": response.content})
        tool_results = []
        finished = False

        for call in tool_uses:
            result.tool_calls += 1
            if call.name == "emit_config":
                # The draft arrives as tool input rather than as parsed text: it works
                # identically on every provider, whereas `messages.parse` support
                # varies, and a research run should not fail at the last step over that.
                draft, error = _validate_draft(call.input)
                result.draft = draft
                if error:
                    draft_errors.append(error)
                    # Hand the validation error back so the model can fix it, rather
                    # than discarding a run that is one field away from correct.
                    tool_results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": call.id,
                            "content": f"REJECTED: {error}. Fix and call emit_config again.",
                            "is_error": True,
                        }
                    )
                else:
                    # A successful retry clears the earlier rejections. Keeping them
                    # would mark a recovered run as failed, which is the whole point
                    # of handing the error back in the first place.
                    draft_errors.clear()
                    tool_results.append(
                        {"type": "tool_result", "tool_use_id": call.id, "content": "accepted"}
                    )
                    finished = True
                continue

            if call.name == "probe_series":
                result.probes += 1
            log.info("  tool: %s(%s)", call.name, json.dumps(call.input)[:120])
            tool_results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": call.id,
                    "content": harness_tools.execute(call.name, dict(call.input)),
                }
            )

        messages.append({"role": "user", "content": tool_results})
        if finished:
            break
    else:
        result.errors.append(f"hit the {MAX_ROUNDS}-round cap without emitting a config")

    result.errors.extend(draft_errors)
    result.report = "\n\n".join(texts)

    if result.draft is not None and not result.errors:
        try:
            result.config = result.draft.to_config()
        except Exception as exc:  # noqa: BLE001
            result.errors.append(f"draft failed final validation: {type(exc).__name__}: {exc}")

    log.info(
        "%s: %d round(s), %d tool call(s), %d probe(s)",
        economy.iso3, result.rounds, result.tool_calls, result.probes,
    )
    return result


# Roughly four characters to a token. Deliberately conservative: the ceiling that
# matters is the model's, and being wrong in this direction costs a little context
# while being wrong in the other costs the whole country.
_CHARS_PER_TOKEN = 4
_CONTEXT_BUDGET_CHARS = 600_000 * _CHARS_PER_TOKEN
_STUB = "[earlier tool result dropped to stay within the context window]"


def _compact(messages: list[dict]) -> int:
    """Replace the oldest tool results with a stub when the transcript gets large.

    Every tool result stays in the conversation for every later turn, so a long
    research run grows quadratically in cost and eventually stops being sendable:
    the US run reached 2,237,501 tokens against a 1,000,000 limit and died at
    round 30 with nothing to show for forty-five tool calls.

    Oldest first, because the recent ones are what the model is reasoning about;
    the early enumerations have already done their job. Returns how many were
    dropped, for the provenance record.
    """
    size = sum(len(str(m.get("content", ""))) for m in messages)
    if size <= _CONTEXT_BUDGET_CHARS:
        return 0

    dropped = 0
    for message in messages:
        if size <= _CONTEXT_BUDGET_CHARS:
            break
        content = message.get("content")
        if message.get("role") != "user" or not isinstance(content, list):
            continue
        for block in content:
            if not (isinstance(block, dict) and block.get("type") == "tool_result"):
                continue
            existing = str(block.get("content", ""))
            if len(existing) <= len(_STUB):
                continue
            size -= len(existing) - len(_STUB)
            block["content"] = _STUB
            dropped += 1
    if dropped:
        log.warning("  context budget exceeded; dropped %d earlier tool result(s)", dropped)
    return dropped


def _call(
    provider: Provider,
    messages: list[dict],
    tool_schemas: list[dict],
    result: ResearchResult,
):
    """One model call, with the pacing and throttle handling Bedrock requires."""
    for attempt in range(1, MAX_THROTTLE_RETRIES + 1):
        # An agentic loop fires calls in bursts (call -> tool -> call -> ...), and a
        # tight Bedrock rate limit trips on the burstiness rather than the volume.
        if provider.pacing_seconds:
            time.sleep(provider.pacing_seconds)
        try:
            return provider.client.messages.create(
                model=provider.model,
                # A catalog turn is the largest output this agent produces: one
                # emit_config carrying the whole config plus an entry per survey the
                # country publishes, each with access steps and variable lists. At
                # 8192 that truncates mid-JSON on a country with several surveys, and
                # a truncated tool input reads as a malformed draft rather than as a
                # length problem.
                max_tokens=16000,
                system=SYSTEM,
                tools=tool_schemas,
                messages=messages,
            )
        except anthropic.PermissionDeniedError as exc:
            message = explain_permission_denied(provider.model)
            log.error("%s", message)
            result.errors.append(message)
            return None
        except (
            anthropic.RateLimitError,
            anthropic.APITimeoutError,
            anthropic.APIConnectionError,
            anthropic.InternalServerError,
        ) as exc:
            if attempt == MAX_THROTTLE_RETRIES:
                result.errors.append(f"gave up after {attempt} throttled attempts: {exc}")
                return None
            wait = min(2.0 * 2 ** (attempt - 1), 60.0)
            log.warning(
                "  throttled (%s), attempt %d/%d; waiting %.0fs",
                type(exc).__name__, attempt, MAX_THROTTLE_RETRIES, wait,
            )
            time.sleep(wait)
        except anthropic.BadRequestError as exc:
            result.errors.append(f"bad request: {str(exc)[:300]}")
            return None
    return None


def _unwrap_envelope(payload: dict) -> dict:
    """Unwrap a single-key wrapper the model sometimes adds.

    Models frequently nest the whole object under a descriptive key —
    ``{"config": {...}}`` — even when the schema is flat. Pydantic then reports
    every top-level field as missing, which is eight confusing errors for one
    structural mistake. Unwrapping is safe because the check is specific: exactly
    one key, its value a dict, and that dict carrying the discriminating field.
    """
    if "iso3" in payload:
        return payload
    candidates = [v for v in payload.values() if isinstance(v, dict) and "iso3" in v]
    if len(payload) == 1 and len(candidates) == 1:
        log.info("  unwrapped a single-key envelope around the draft")
        return candidates[0]
    return payload


def _validate_draft(payload: dict) -> tuple[ConfigDraft | None, str]:
    """Validate the emitted draft. Returns (draft, error_message)."""
    payload = _unwrap_envelope(dict(payload))
    try:
        draft = ConfigDraft.model_validate(payload)
    except Exception as exc:  # noqa: BLE001
        return None, f"draft did not match the schema: {type(exc).__name__}: {exc}"
    try:
        draft.to_config()
    except Exception as exc:  # noqa: BLE001
        # The real config's invariants doing their job — a nominal series that is
        # not nominal, a CPI that is not monthly, a survey with no date.
        return draft, f"{type(exc).__name__}: {exc}"
    return draft, ""
