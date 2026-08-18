"""Stage 1 — the aggregate target: real GDP per capita, local currency, daily.

The order of operations is the whole content of this module, so it is spelled out
rather than left implicit in the call sequence:

1. **Quarterly nominal GDP**, local currency (channel 1).
2. **÷ population**, log-linearly interpolated to quarterly → nominal GDP/cap.
3. **÷ CPI**, at the quarter's average level → *real* GDP/cap, LCU.
4. **Deseasonalise** — after deflation, never before. Published quarterly GDP is
   seasonally adjusted but the CPI is not, so step 3 puts the CPI's own season
   into a series that was clean going in. Re-adjusting here takes it back out.
5. **Annual anchor** (channel 2): the same nominal → per-capita → CPI treatment
   applied to annual national accounts. This sets level and trend; the quarterly
   series only ever supplies within-year shape.
6. **Denton benchmarking** — reconcile the quarterly indicator to every annual
   anchor point exactly, preserving sub-annual shape.
7. **Boot–Feibes–Lisman** — step down quarterly → monthly → daily, smoothly.
8. **Official monthly wages** (channel 4), where the country publishes them: same
   CPI, same base, same deseasonalisation, then moment-matched. Kept as a separate
   indicator rather than folded in here, so `harmonise` can weigh it against the
   survey channel on equal terms.

Working units are an **annualised rate** throughout, not a per-period flow. A
quarter's annualised rate is the average of its months' annualised rates, which
makes every disaggregation step an averaging constraint and keeps daily values at
an interpretable magnitude instead of one 365th of one.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import pandas as pd

from realcast.econ.align import MomentMatch, moment_match
from realcast.econ.deflate import Deflator
from realcast.econ.deseason import deseasonalise, seasonal_strength
from realcast.econ.percapita import forward_extrapolated_days, interpolate_population
from realcast.econ.tempdisagg import boot_feibes_lisman, denton
from realcast.guards import (
    PriceBasis,
    assert_benchmarked,
    assert_no_future_leak,
    assert_not_producer_real,
    assert_positive,
)
from realcast.provenance import Vintage, VintageStore, hosts_referenced
from realcast.schemas import CountryConfig
from realcast.sources import load_series, sanity_check_level
from realcast.validate import Report, compare_sources, validate_series

log = logging.getLogger(__name__)


@dataclass
class Stage1Result:
    """The aggregate target at every frequency, plus how it was built."""

    daily: pd.Series
    monthly: pd.Series
    quarterly: pd.Series
    annual_anchor: pd.Series
    price_basis: PriceBasis
    deflator: Deflator
    wage_indicator: pd.Series | None = None
    wage_match: MomentMatch | None = None
    provenance: dict = field(default_factory=dict)


def build(
    config: CountryConfig,
    *,
    as_of: pd.Timestamp | None = None,
    refresh: bool = False,
) -> Stage1Result:
    """Build Stage 1 for one country."""
    as_of = pd.Timestamp(as_of or pd.Timestamp.utcnow().tz_localize(None)).normalize()
    from realcast.config import settings

    provenance: dict = {"iso3": config.iso3, "as_of": str(as_of.date()), "channels": {}}

    # -- fetch -------------------------------------------------------------
    gdp_a, gdp_a_meta = load_series(config.gdp_annual, config.iso3, refresh=refresh)
    pop_a, pop_meta = load_series(config.population, config.iso3, refresh=refresh)
    cpi_m, cpi_meta = load_series(config.cpi, config.iso3, refresh=refresh)

    gdp_q: pd.Series | None = None
    gdp_q_meta: dict = {"status": "not published at quarterly frequency"}
    if config.gdp_quarterly is not None:
        gdp_q, gdp_q_meta = load_series(config.gdp_quarterly, config.iso3, refresh=refresh)
        # A producer-deflated series would bring the GDP deflator's basket with it,
        # and no downstream step could tell that from a CPI-deflated one.
        assert_not_producer_real(gdp_q_meta.get("name", ""), config.gdp_quarterly.notes)

    assert_not_producer_real(gdp_a_meta.get("name", ""), config.gdp_annual.notes)
    sanity_check_level(gdp_a, config.gdp_annual, f"{config.iso3} annual GDP")

    provenance["channels"]["quarterly_gdp"] = gdp_q_meta
    provenance["channels"]["annual_gdp"] = gdp_a_meta
    provenance["channels"]["population"] = pop_meta
    provenance["channels"]["cpi"] = cpi_meta
    provenance["hosts_contacted"] = hosts_referenced(
        *(m.get("source_url", "") for m in (gdp_q_meta, gdp_a_meta, pop_meta, cpi_meta))
    )

    # -- plausibility validation on every raw series -----------------------
    validation = Report()
    channels = [
        ("annual_gdp", gdp_a, config.gdp_annual),
        ("population", pop_a, config.population),
        ("cpi", cpi_m, config.cpi),
    ]
    if gdp_q is not None and config.gdp_quarterly is not None:
        channels.insert(0, ("quarterly_gdp", gdp_q, config.gdp_quarterly))
    for label, series, spec in channels:
        validation.findings.extend(
            validate_series(
                series, name=f"{config.iso3}/{label}", freq=str(spec.frequency)
            ).findings
        )
    validation.log_summary(config.iso3)
    provenance["validation"] = validation.to_dict()

    # -- revision detection against the last run --------------------------
    store = VintageStore(settings().cache_dir / "vintages" / f"{config.iso3}.json")
    revisions = []
    for meta in (gdp_q_meta, gdp_a_meta, pop_meta, cpi_meta):
        if "vintage" in meta:
            change = store.record(Vintage(**meta["vintage"]))
            if change:
                revisions.append(change)
    store.save()
    provenance["revisions_since_last_run"] = revisions
    if any(r.get("silent_restatement") for r in revisions):
        log.warning(
            "%s: a source restated history without changing its reported release date",
            config.iso3,
        )

    # -- the shared price basis -------------------------------------------
    base_period = config.cpi_base_period or settings().cpi_base_period
    deflator = Deflator.build(
        cpi_m,
        base_period,
        config.cpi.code,
        source_frequency=str(config.cpi.frequency),
    )
    basis = PriceBasis.of(deflator, config.currency)
    provenance["price_basis"] = basis.to_dict() | {
        "base_period_source": "country override" if config.cpi_base_period else "fleet default",
        "cpi_source_frequency": deflator.source_frequency,
        "cpi_interpolated_from_quarterly": deflator.interpolated_from_quarterly,
    }
    if deflator.interpolated_from_quarterly:
        log.info(
            "%s: CPI is published quarterly; within-quarter price path is interpolated",
            config.iso3,
        )

    # -- quarterly indicator (absent for annual-only countries) ------------
    indicator: pd.Series | None = None
    if gdp_q is not None:
        quarterly = _real_per_capita(gdp_q, pop_a, deflator, freq="Q")
        quarterly_annualised = (quarterly * 4).rename("real_gdp_pc_q")
        provenance["seasonal_strength_quarterly"] = seasonal_strength(quarterly_annualised)
        indicator = deseasonalise(quarterly_annualised).dropna()
        assert_positive(indicator, context=f"{config.iso3} quarterly real GDP/cap")

    # -- annual anchor -----------------------------------------------------
    anchor = _real_per_capita(gdp_a, pop_a, deflator, freq="Y").rename("anchor")
    assert_positive(anchor, context=f"{config.iso3} annual anchor")
    provenance["usable_history"] = {
        "annual_anchor": f"{anchor.index[0]}..{anchor.index[-1]}",
        "annual_periods_dropped_before_cpi": int(len(gdp_a) - len(anchor)),
        "cpi_coverage": f"{deflator.monthly.index[0]}..{deflator.monthly.index[-1]}",
        "population_coverage": f"{pop_a.index[0]}..{pop_a.index[-1]}",
        # How far the per-capita denominator is held flat past its last published
        # figure. Reported because it is an assumption, not a measurement.
        "population_held_flat_days": forward_extrapolated_days(pop_a, quarterly.index),
        "cpi_held_flat_days": max(
            0,
            (
                pd.PeriodIndex(quarterly.index).to_timestamp(how="end").max()
                - deflator.monthly.index[-1].end_time
            ).days,
        ),
    }

    # -- reconcile to the annual anchor -----------------------------------
    if indicator is not None:
        # Denton: keep the quarterly indicator's within-year shape while forcing it
        # onto every annual benchmark.
        quarterly_dates = indicator.index.to_timestamp(how="end").normalize()
        quarterly_on_dates = pd.Series(
            indicator.to_numpy(), index=quarterly_dates, name="indicator"
        )
        benchmarked_q = denton(
            quarterly_on_dates, anchor, high_freq="Q", aggregation="average", order=1
        )
        errors = assert_benchmarked(
            benchmarked_q,
            anchor,
            high_freq="Q",
            aggregation="average",
            context=f"{config.iso3} Denton quarterly→annual",
        )
        provenance["within_year_shape"] = "from quarterly GDP (Denton benchmarked)"
        provenance["denton_worst_relative_error"] = (
            float(errors.abs().max()) if len(errors) else 0.0
        )
        provenance["denton_benchmarks_applied"] = int(len(errors))
    else:
        # No quarterly source. BFL alone gives the smoothest path consistent with the
        # annual benchmarks — which is what it is for. The honest statement is that
        # there is no within-year shape here, only a smooth interpolation of the
        # annual path, and provenance says exactly that rather than implying the
        # sub-annual movement was measured.
        quarterly_index = pd.period_range(
            anchor.index[0].start_time, anchor.index[-1].end_time, freq="Q"
        ).to_timestamp(how="end").normalize()
        benchmarked_q = boot_feibes_lisman(
            anchor, quarterly_index, high_freq="Q", aggregation="average"
        )
        assert_benchmarked(
            benchmarked_q,
            anchor,
            high_freq="Q",
            aggregation="average",
            context=f"{config.iso3} BFL annual→quarterly",
        )
        provenance["within_year_shape"] = (
            "NONE — no quarterly GDP is published for this country. The sub-annual path "
            "is a smooth interpolation of the annual anchor, not measured movement."
        )

    # -- step down to monthly, then daily ---------------------------------
    quarterly_periods = pd.Series(
        benchmarked_q.to_numpy(),
        index=pd.PeriodIndex(benchmarked_q.index, freq="Q"),
        name="real_gdp_pc",
    )
    monthly_index = pd.period_range(
        quarterly_periods.index[0].start_time, quarterly_periods.index[-1].end_time, freq="M"
    ).to_timestamp(how="end").normalize()
    monthly = boot_feibes_lisman(
        quarterly_periods, monthly_index, high_freq="M", aggregation="average"
    ).rename("real_gdp_pc_m")
    assert_benchmarked(
        monthly,
        quarterly_periods,
        high_freq="M",
        aggregation="average",
        context=f"{config.iso3} BFL quarterly→monthly",
    )

    monthly_periods = pd.Series(
        monthly.to_numpy(), index=pd.PeriodIndex(monthly.index, freq="M"), name="real_gdp_pc"
    )
    daily_index = pd.date_range(
        monthly_periods.index[0].start_time, monthly_periods.index[-1].end_time, freq="D"
    )
    daily = boot_feibes_lisman(
        monthly_periods, daily_index, high_freq="D", aggregation="average"
    ).rename("real_gdp_pc_d")
    assert_positive(daily, context=f"{config.iso3} daily Stage 1")
    assert_no_future_leak(daily, as_of, context=f"{config.iso3} daily Stage 1")

    # -- channel 4: official monthly wages --------------------------------
    wage_indicator: pd.Series | None = None
    wage_match: MomentMatch | None = None
    if config.wage_monthly is not None:
        wage_indicator, wage_match, wage_prov = _build_wage_channel(
            config, deflator, monthly_periods, refresh=refresh
        )
        provenance["channels"]["monthly_wage"] = wage_prov
    else:
        provenance["channels"]["monthly_wage"] = {
            "status": "not published",
            "note": (
                "This country's statistics office publishes no official monthly wage series. "
                "Recorded as absent rather than substituting a series that is not a wage."
            ),
        }

    # -- cross-check any channel with a second configured source ----------
    provenance["cross_checks"] = _run_cross_checks(
        config,
        {k: v for k, v in {"gdp_quarterly": gdp_q, "gdp_annual": gdp_a,
         "population": pop_a, "cpi": cpi_m}.items() if v is not None},
        refresh=refresh,
    )

    return Stage1Result(
        daily=daily,
        monthly=monthly,
        quarterly=benchmarked_q,
        annual_anchor=anchor,
        price_basis=basis,
        deflator=deflator,
        wage_indicator=wage_indicator,
        wage_match=wage_match,
        provenance=provenance,
    )


def _run_cross_checks(
    config: CountryConfig,
    primaries: dict[str, pd.Series],
    *,
    refresh: bool,
) -> list[dict]:
    """Compare each configured second source against its primary.

    Runs on the **normalised** series — after `load_series` has scaled units to
    plain local currency — so a gap reflects the sources disagreeing rather than
    one being quoted in millions and the other in billions.

    The primary is always what gets used. This records the disagreement; it does
    not resolve it, because resolving it means reading two agencies' definitions,
    and a pipeline that silently picked one would hide the question.
    """
    results: list[dict] = []
    for channel, spec in config.cross_checks.items():
        primary = primaries.get(channel)
        if primary is None:
            results.append(
                {"channel": channel, "status": "skipped", "reason": "channel not built"}
            )
            continue
        try:
            secondary, meta = load_series(spec, config.iso3, refresh=refresh)
            primary_code = getattr(config, channel).code
            conflict = compare_sources(
                primary,
                secondary,
                channel=channel,
                primary_code=primary_code,
                secondary_code=spec.code,
            )
            results.append({"status": "compared", **conflict.to_dict()})
            if "CONFLICT" in conflict.verdict:
                log.warning("%s/%s %s", config.iso3, channel, conflict.verdict)
        except Exception as exc:  # noqa: BLE001
            # A broken cross-check must not fail the build: it is a diagnostic, and
            # the primary source is unaffected by the second one being unreachable.
            results.append(
                {
                    "channel": channel,
                    "status": "failed",
                    "secondary_code": spec.code,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            log.warning("%s: cross-check for %s failed (%s)", config.iso3, channel, exc)
    return results


def trim_to_usable_coverage(
    nominal: pd.Series,
    deflator: Deflator,
    annual_population: pd.Series,
    *,
    freq: str,
) -> pd.Series:
    """Restrict a series to the span **every** required input covers.

    The usable history is the *intersection*, not the CPI's span alone. A national
    accounts series routinely starts decades before one of its denominators: US
    quarterly GDP runs from 1947 and its CPI from 1955, but World Bank population
    only from 1960. Trimming to the CPI alone leaves five years that have a price
    index and no population, and the per-capita step then has nothing to divide by.

    Getting this wrong is not subtle — `interpolate_population` refuses to
    extrapolate backwards, so it raises. That is the correct behaviour and the
    reason this is a trim rather than a fill: those years are genuinely outside the
    usable history, and inventing population for them would put a plausible number
    on a period nobody measured.

    An *interior* gap is a different matter and is left to `Deflator.deflate_flow`
    to reject: it means a source is broken, and bridging across it would invent
    price history rather than merely shorten the sample.
    """
    periods = (
        nominal.index.asfreq(freq)
        if isinstance(nominal.index, pd.PeriodIndex)
        else pd.DatetimeIndex(nominal.index).to_period(freq)
    )

    cpi_covered = deflator.period_average(freq)
    start, end = cpi_covered.index.min(), cpi_covered.index.max()

    population = annual_population.dropna()
    if not population.empty:
        # Population is annual; its first covered period at `freq` is the start of
        # its first year, since within a covered year interpolation is well defined.
        pop_index = (
            population.index
            if isinstance(population.index, pd.PeriodIndex)
            else pd.DatetimeIndex(population.index).to_period("Y")
        )
        pop_start = pop_index.min().start_time.to_period(freq)
        start = max(start, pop_start)

    inside = (periods >= start) & (periods <= end)
    return nominal[inside]


def _real_per_capita(
    nominal: pd.Series,
    annual_population: pd.Series,
    deflator: Deflator,
    *,
    freq: str,
) -> pd.Series:
    """nominal LCU → ÷ population → ÷ CPI. In that order, at frequency `freq`."""
    trimmed = trim_to_usable_coverage(nominal, deflator, annual_population, freq=freq)
    if trimmed.empty:
        population = annual_population.dropna()
        raise ValueError(
            f"no period of the nominal series falls inside the span covered by both the "
            f"CPI ({deflator.monthly.index[0]}..{deflator.monthly.index[-1]}) and "
            f"population ({population.index[0] if len(population) else 'empty'}.."
            f"{population.index[-1] if len(population) else 'empty'})"
        )
    population = interpolate_population(annual_population, trimmed.index)
    per_capita = (trimmed.astype(float) / population).rename("nominal_gdp_pc")
    return deflator.deflate_flow(per_capita, freq)


def _build_wage_channel(
    config: CountryConfig,
    deflator: Deflator,
    stage1_monthly: pd.Series,
    *,
    refresh: bool,
) -> tuple[pd.Series | None, MomentMatch | None, dict]:
    """Official monthly wages, given the same treatment as every other channel.

    Dated to the month of observation and deflated by that month's CPI — a wage
    series dated to its publication month rather than its reference month would
    be lagged by however long the office takes to publish, which is exactly the
    horizon a nowcast is trying to close.
    """
    spec = config.wage_monthly
    assert spec is not None
    try:
        nominal, meta = load_series(spec, config.iso3, refresh=refresh)
        assert_not_producer_real(meta.get("name", ""), spec.notes)
        real = deflator.deflate_flow(nominal, "M")
        adjusted = deseasonalise(real).dropna()
        match = moment_match(adjusted, stage1_monthly)
        indicator = match.apply(adjusted).rename("wage_indicator")
        meta = {
            **meta,
            "status": "built",
            "moment_match_slope": match.slope,
            "moment_match_overlap": match.overlap,
            "seasonal_strength": seasonal_strength(real),
        }
        return indicator, match, meta
    except Exception as exc:  # noqa: BLE001
        # A missing fourth channel must not take the country down — Stage 1's
        # level and trend come from national accounts, not from wages. But the
        # reason is recorded, because "no wage channel" and "wage channel failed"
        # call for different follow-ups.
        log.warning("%s: wage channel unavailable (%s)", config.iso3, exc)
        return None, None, {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
