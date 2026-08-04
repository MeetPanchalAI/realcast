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

- **Enumerate, never generate.** A config must give a directory index and a regex,
  not a per-year file list. Generating candidate names breaks on the first month a
  publisher skips, and a 404 then means nothing — you cannot tell "not released"
  from "never existed".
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

## State of the repo, honestly

**Working and verified against live APIs.** Stage 1 builds for the four committed
economies (BRA, MEX, ZAF, POL) off IMF IFS and World Bank. Brazil returns 35,550
BRL/capita annualised in 2015 prices for 2025Q1 — consistent with ~57,700 BRL
nominal and a 1.75× CPI rise since 2015. Denton reconciles at machine precision.

**87 tests pass**, including an end-to-end integration build on synthetic data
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
tests/              87 tests; test_integration.py builds against a known truth
```
