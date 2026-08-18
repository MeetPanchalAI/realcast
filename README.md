# realcast

A nowcast of **real GDP per capita, in local currency**, for the 40 largest
economies — harmonising four independent data channels, refreshed on a schedule,
with an agent that researches each country's sources so adding one is a command
rather than a project.

```bash
realcast status                  # which of the 40 are buildable
realcast research --iso3 MEX     # agent finds sources -> drafts a config
git diff configs/countries/      # a human reads it
realcast run --iso3 MEX          # build one country
realcast fleet                   # build all 40, publish one panel
```

---

## The one rule everything obeys

> **Every source is divided by the SAME CPI, at the SAME base, in LOCAL CURRENCY.
> Nothing becomes USD or PPP until every channel is already real and aligned.**

```
nominal LCU ── ÷ population ── ÷ CPI ── deseasonalise ── harmonise
                                                            └── only then, for display → USD/PPP
```

**We do not use the producer's published real GDP.** It is deflated by the **GDP
deflator** — a different basket from the CPI, carrying investment, government and
exports, excluding imports. Survey income can *only* be CPI-deflated. Bridge a
deflator-deflated GDP against a CPI-deflated survey and the bridge fits the wedge
between two price indices and reports it as economics. So we take **nominal** GDP
and deflate it ourselves.

That identity is **asserted, not trusted**. Every `Deflator` carries a fingerprint
over its source, base period and values; [guards.py](realcast/guards.py) refuses to
combine two series whose fingerprints differ, and a config naming a `constant
price` / `chained` / `volume` series is rejected at load time. Two series deflated
by different CPIs fail *invisibly* — they stay plausible and quietly stop meaning
the same thing — which is exactly why the check has to be mechanical.

---

## The four channels

| # | Channel | Frequency | What it contributes |
|---|---------|-----------|---------------------|
| 1 | **Quarterly nominal GDP**, local currency | Q | within-year shape |
| 2 | **Annual anchor** (nominal GDP + population) | A | **level and trend** |
| 3 | **Household survey** income or wages, dated | daily / monthly | the recent edge |
| 4 | **Official monthly wages**, where published | M | shape, published early |

Channel 4 does not exist everywhere. Where it doesn't, the config says
`wage_monthly: null` and `realcast status` reports "none published" — rather than
substituting a unit-labour-cost index, which is not a wage.

---

## Stage 1 — the aggregate target

Annual national accounts set **level and trend**; quarterly GDP supplies only
**within-year shape**.

1. Quarterly nominal GDP, LCU → **÷ population** (log-linear interpolation) →
   **÷ CPI** at the quarter's average level.
2. **Deflate, THEN deseasonalise — in that order.** Published quarterly GDP is
   seasonally adjusted but the CPI is *not*. Dividing one by the other puts the
   CPI's own seasonality straight back into "real" GDP. Get the order wrong and
   nothing tells you: the series stays smooth and plausible and carries a
   spurious annual cycle forever.
3. **Proportional Denton** benchmarking → reconciles to every annual anchor while
   preserving sub-annual shape. Measured error on the live Brazil build:
   **2.4e-16 across 29 benchmarks.**
4. **Boot–Feibes–Lisman** disaggregation → smooth monthly, then daily.

Denton and BFL have no maintained Python implementation (R's `tempdisagg` is the
reference), so both are built here from their primary definitions as KKT-solved
quadratic programs — [econ/tempdisagg.py](realcast/econ/tempdisagg.py).

Working units are an **annualised rate**, so every disaggregation is an averaging
constraint and daily values stay interpretable instead of being 1/365th of one.

---

## Stage 2 — the survey channel

Per survey: enumerate what the publisher serves → parse only the needed columns →
date every record → **deflate each record at the CPI of its own date** → aggregate
in variable trailing windows → deseasonalise → bridge onto Stage 1.

### Sample bias is the whole problem

On any given day the sample is small and *not random*. A field crew works one
state this week and another next week; response rates differ by household type.
Left alone, the series moves with **who got surveyed** as much as with income —
and reports "incomes rose 3%" when the crew simply moved to a richer state.

**Raking** (iterative proportional fitting) removes it: each window is reweighted
so its demographic margins match a fixed reference composition, so what varies
between windows is income, not composition. Two details that took getting right:

- The trim bounds each record's **cumulative** adjustment, not each iteration's
  step. Bounding only the step bounds nothing — four passes of a 10× cap compound
  to 10,000×.
- The window **widens until raking converges**, not just until it is large enough.
  These come apart exactly when it matters: if a crew works one region for a
  month, a one-week window is plentifully large, contains a single region, and
  raking has nothing to trade against. On the integration fixture the window
  auto-widens from 7 to 28 days and 98% of windows rake successfully.

### The frequency ladder — take the finest the survey actually has

| Survey gives you | Assigned date | Series |
|---|---|---|
| day of interview | the real date | daily |
| month of interview | mid-month (`avg_interview_day`, default 15) | monthly |
| quarter only | mid-quarter, day 15 | quarterly |
| year only / no date | — | **rejected** |

Mid-month is the *expected value* of an unknown interview date, not precision
invented. A year-only survey is rejected rather than spread flat across twelve
months — the bridge would happily fit that flat line and report confident
within-year structure the survey never measured.

### The survey never sets the level

Its level reflects its own frame, income concept and non-response, none of them
comparable to national accounts. What it knows and Stage 1 cannot is *what
happened in the last few weeks*. So the bridge — `log(stage1) = a + b·log(survey)`
— maps it onto Stage 1's scale, and it is **gated**: too short an overlap, a
wrong-signed slope, or no explanatory power and the survey is rejected outright.
On a few dozen noisy points almost any two series correlate.

---

## Harmonising

By the time channels are combined they are all real, per-capita, same currency,
same CPI, same base, deseasonalised — which is the only thing that makes the
combination legitimate, and `guards` has checked it rather than assumed it.

A **bridge equation** regresses Stage 1's log level on causal transforms of the
indicators, then carries the series past Stage 1's end. Where Stage 1 exists it is
reported **unchanged** — indicators extend national accounts, never overwrite
them. Only the tail is modelled, and the splice residual is decayed so the join
does not read as an economic event.

- **Strictly causal predictors.** Trailing windows and backward lags only. A
  centred filter at the last observation uses data that will not exist at run
  time, and the backtest then looks *better* than the live system ever will.
- **Sign-constrained ridge.** Household income and wages move *with* real GDP per
  capita — a pre-committed mechanism. A coefficient that fits the opposite sign is
  driven to **exactly zero**, not shrunk toward it; a clipped coefficient still
  consumes variance that gets misattributed elsewhere.

---

## The agent

`realcast research --iso3 MEX` runs Claude with server-side web search and fetch to
find the national statistics office, its microdata portal, and the aggregator codes
that **actually resolve** — then emits a schema-constrained draft that is validated
through `CountryConfig` before a human reads the diff.

Two things it is built to get right, because both are silent failures:

- **Never claim a file exists without evidence from the publisher.** Prefer a
  directory index and a regex (`index_url` + `file_pattern`) over a per-year file
  list: a listing surfaces periods and renamings nobody predicted. Where a
  publisher serves files but *no index anywhere* — INDEC returns the same homepage
  for every path — use `url_template` + `period_start`/`period_end`, which
  constructs each URL and then **probes it**, keeping only those whose bytes prove
  they are a file. That probe is what makes construction safe: publishers that
  soft-404 answer a missing file with `200 OK` and an HTML page, so status codes
  alone would invent periods. This rule used to read "enumerate, never generate",
  and the blanket ban cost us Argentina's EPH — open, quarterly, fully fetchable,
  and unreachable for want of an index.
- **Revision suffixes must be optional in the pattern.** Publishers add and drop
  them without notice. A pattern pinned to one convention keeps matching old years
  and silently stops seeing new ones, while the run still reports success. The
  cache is keyed on **filename**, not period, so a re-released revision re-parses.

**The LLM never touches the scheduled build.** Discovery is on demand; the committed
YAML is what the daily job runs. So the AWS box needs no API key, a model change
cannot alter a published series, and every number traces to a source a person
signed off on.

---

## Deploying

```bash
docker build -f deploy/Dockerfile -t $ACCT.dkr.ecr.$REGION.amazonaws.com/realcast:latest .
docker push  $ACCT.dkr.ecr.$REGION.amazonaws.com/realcast:latest

# Run once first — this is the execution that finds the missing IAM permission.
python deploy/processing_job.py run --image ... --role ... \
  --s3-out s3://BUCKET/exports --s3-state s3://BUCKET/state

python deploy/processing_job.py schedule --image ... --role ... \
  --schedule-role ... --s3-out s3://BUCKET/exports --s3-state s3://BUCKET/state \
  --cron "cron(30 6 * * ? *)"
```

**Set `--s3-state`.** It is where the fetch/parse cache lives between runs. Omit it
and every run starts cold and re-downloads every survey period ever published.

**Do not use a cron inside a Studio space.** It dies when the space stops, and it
dies *silently* — the panel stops updating while every dashboard still shows the
last good file.

Outputs land in `s3://BUCKET/exports/`: `panel_all_countries.csv` (written
atomically), per-country `nowcast_<ISO3>.csv` and `provenance_<ISO3>.json`, and a
`MANIFEST.json` carrying the commit, row counts, and — separately — real failures
versus countries still awaiting research. Those two are kept apart deliberately: a
genuine regression must not hide among the not-yet-configured majority.

---

## Retrieval, provenance and validation

The layers that make a figure auditable rather than merely present.

| Concern | How it is handled |
|---|---|
| **Vintage** | Every series records the agency's own release date (`source_updated`) *and* when the aggregator harvested it (`harvested_at`). Different questions: a stale harvest of a fresh release serves old numbers under a currently-named series. `harvest_lag_days` is reported. |
| **Revisions** | `values_digest` hashes the observations, so a restatement is caught even when the period range and release date are unchanged. Changes are classified *extended* / *revised* / *shortened*, and a values change with an unchanged release date is flagged `silent_restatement`. |
| **Definitions** | Surveys carry `income_basis` (gross/net), `income_unit` (household/per-capita/equivalized), `reference_period`, and the statistic actually computed — a **weighted geometric mean**, not a mean or a published median. A day-dated survey whose income question covers a year is rejected: the value would be dated up to twelve months after it was earned. |
| **Pagination** | Followed via the response's own `pages`, not assumed away by a large `per_page`. |
| **Retries** | Exponential backoff on 429/5xx/timeout, honouring `Retry-After`. Jitter is hashed from `(url, attempt)` rather than drawn from an RNG, so reruns stay bit-identical. Non-retryable 4xx fails immediately instead of spending the rate limit. |
| **Validation** | Year-over-year, level-break (trailing window only), range, and interior-gap checks. Findings are structured and land in provenance; the log gets a summary. |
| **Cross-source** | Optional `cross_checks` fetch a second source per channel, normalise it identically, and report the gap. Never blended — an average matches neither agency's published figure. Brazil: World Bank vs IMF annual GDP agree to a median log gap of **1.7e-08**. |
| **Fetch log** | Every attempt — cache hit, success, retry, failure — archived to `fetch_log.jsonl` beside the outputs, so "what did it try" is answerable. |
| **Panel schema** | Declared in [panel.py](realcast/panel.py), validated *before* write, shipped as `panel_schema.json`. Rejects undeclared columns, duplicate `(iso3, date)`, and mixed CPI bases within a country. |
| **Resume** | Checkpointed per country, keyed on `(as_of, config digest)`. A changed config invalidates its checkpoint; a previous *failure* is retried. A targeted rebuild carries other countries forward rather than truncating the panel. |
| **Reach** | `realcast doctor` probes every host the configs name and reports credential status. |

**Distinguishing fetched from recalled** is structural: the scheduled build makes
zero LLM calls, so every value is fetched by construction. The agent writes
*configs* a human reviews; it never emits a data value.

**On plausible fill.** Forward carry past a source's last observation is allowed —
population and CPI publish with a lag, and a nowcast legitimately runs a little
past them — but the distance is reported as `population_held_flat_days` and
`cpi_held_flat_days`. Reaching *backwards* before a source begins is refused
outright.

## State of the repo, honestly

**Working and verified against live APIs.** Stage 1 builds for the four committed
economies (BRA, MEX, ZAF, POL) off IMF IFS and World Bank. Brazil returns 35,550
BRL/capita annualised in 2015 prices for 2025Q1 — consistent with ~57,700 BRL
nominal and a 1.75× CPI rise since 2015. Denton reconciles at machine precision.

**141 tests pass**, including an end-to-end integration build on synthetic data
whose true real path is known in closed form: the nowcast extends 91 days past
national accounts and lands **0.81%** from the truth, using both the survey and
wage channels.

**Not yet done, and it is real work:**

- **36 of 40 economies have no config.** Each needs `realcast research` plus human
  review. The fleet reports them as `awaiting_research`, not as failures.
- **No live survey is configured.** Stage 2 is exercised only by the integration
  fixture. Brazil's PNADC is the obvious first one (open, quarter-dated household
  income) but it is ~11 GB across its quarters and belongs in a dedicated backfill.
  A config block written without verifying it would fail on the first scheduled run.
- **No live channel-4 wage series.** None of the aggregators checked publish
  monthly nominal wages in local currency for these four; the code path is tested
  against the fixture, and finding real codes is a job for the research agent.
- **USD/PPP display conversion is not implemented.** The panel is local-currency
  only, which is the correct internal representation; the display rescale is a
  last, separate step.
- **Nothing has run on AWS.** The Dockerfile and scheduler wiring are written and
  reviewed but untested against a real account — that needs your credentials.

---

## Licence

No licence file yet, which in practice means **all rights reserved** — the code is
public to read, but not yet licensed for reuse or redistribution. If you want to
use it, open an issue and ask.

---

## Layout

```
realcast/
  economies.py     the 40, with currency codes
  schemas.py       typed country config; strict validation at load
  guards.py        the identity assertions
  model.py         causal transforms + sign-constrained ridge
  stage1.py        aggregate target: nominal -> /pop -> /CPI -> deseason -> Denton -> BFL
  stage2.py        survey channel, anchored to Stage 1
  harmonise.py     the bridge equation and the splice
  pipeline.py      one country, or all forty
  econ/            deflate, percapita, deseason, tempdisagg, align
  survey/          observe, rake, window, bridge, load
  sources/         worldbank, dbnomics, discover, cached HTTP
  agent/           the research agent (never in the scheduled path)
configs/countries/  reviewed YAML — the only thing the schedule reads
deploy/             Dockerfile, entrypoint, Processing Job + EventBridge
tests/              141 tests; test_integration.py builds against a known truth
```
