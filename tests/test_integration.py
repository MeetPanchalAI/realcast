"""Full-pipeline integration on synthetic data, no network.

The live configs are Stage-1-only, so this is what actually exercises Stage 2, the
wage channel, and the survey-driven extension past Stage 1's end. Synthetic data
is a feature here rather than a compromise: the true real-GDP-per-capita path is
*known*, so the test can assert the pipeline recovers it — which no test against
live data can do.

Everything is wired through the `csv` provider, the same escape hatch a country
uses when no aggregator republishes its national series.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from realcast import harmonise as harmoniser
from realcast import stage1 as stage1_builder
from realcast import stage2 as stage2_builder
from realcast.schemas import CountryConfig

AS_OF = pd.Timestamp("2026-06-30")
CPI_ANNUAL_INFLATION = 0.05
REAL_GROWTH = 0.02
BASE_POP = 50_000_000.0
# A known true real GDP per capita in the CPI base year, so the assertions below
# are against a target rather than against the pipeline's own output.
TRUE_REAL_PC_2015 = 40_000.0


@pytest.fixture(scope="module")
def synthetic(tmp_path_factory) -> tuple[CountryConfig, pd.Series]:
    """Build a country whose true real GDP/cap path we know exactly."""
    root = tmp_path_factory.mktemp("synthetic")
    rng = np.random.default_rng(42)

    # -- CPI: 5%/yr with a January bump, so it is NOT seasonally adjusted -----
    months = pd.period_range("2010-01", "2026-06", freq="M")
    years_elapsed = np.asarray((months.year - 2015) + (months.month - 1) / 12, dtype=float)
    cpi = np.asarray(
        100 * (1 + CPI_ANNUAL_INFLATION) ** years_elapsed
        * (1 + 0.008 * (np.asarray(months.month) == 1)),
        dtype=float,
    )
    # Rescale so the 2015 *annual mean* is exactly 100 — the same convention the
    # pipeline rebases to. Building the synthetic truth against a CPI that is 100
    # in January 2015 instead would make "real" mean 2015-January prices while the
    # pipeline reports 2015-average prices, and the fixture would be off by the
    # within-year CPI drift (~2.3%) for reasons that have nothing to do with the code.
    cpi = cpi / cpi[months.year == 2015].mean() * 100.0

    # -- population --------------------------------------------------------
    annual = pd.period_range("2010", "2026", freq="Y")
    population = BASE_POP * 1.005 ** (annual.year - 2015)

    # -- the truth: real GDP/cap grows 2%/yr -------------------------------
    def true_real_pc(fractional_year: np.ndarray) -> np.ndarray:
        return TRUE_REAL_PC_2015 * (1 + REAL_GROWTH) ** fractional_year

    # Annual nominal GDP = true real/cap x CPI x population.
    annual_cpi = pd.Series(cpi, index=months).groupby(months.asfreq("Y")).mean()
    annual_nominal = (
        true_real_pc(annual.year - 2015)
        * (annual_cpi.reindex(annual).to_numpy() / 100.0)
        * population
    )

    # Quarterly nominal GDP: a quarter of the annual flow, with a real seasonal
    # pattern the producer has already adjusted away, plus noise.
    quarters = pd.period_range("2010Q1", "2026Q1", freq="Q")
    q_year = (quarters.year - 2015) + (quarters.quarter - 1) / 4
    q_cpi = pd.Series(cpi, index=months).groupby(months.asfreq("Q")).mean()
    q_pop = np.interp(q_year, annual.year - 2015, population)
    quarterly_nominal = (
        true_real_pc(q_year) / 4 * (q_cpi.reindex(quarters).to_numpy() / 100.0) * q_pop
        * (1 + rng.normal(0, 0.004, len(quarters)))
    )

    # -- channel 4: official monthly nominal wages -------------------------
    # A fixed share of real GDP/cap, re-inflated, so it genuinely carries the
    # same signal — and published through 2026-05, ahead of national accounts.
    wage_months = pd.period_range("2012-01", "2026-05", freq="M")
    w_year = (wage_months.year - 2015) + (wage_months.month - 1) / 12
    wage_nominal = (
        true_real_pc(w_year) * 0.045
        * (pd.Series(cpi, index=months).reindex(wage_months).to_numpy() / 100.0)
        * (1 + rng.normal(0, 0.01, len(wage_months)))
    )

    def dump(name: str, index, values) -> str:
        path = root / f"{name}.csv"
        pd.DataFrame({"period": [str(p) for p in index], "value": values}).to_csv(
            path, index=False
        )
        return str(path)

    cpi_path = dump("cpi", months, cpi)
    pop_path = dump("pop", annual, population)
    gdp_a_path = dump("gdp_annual", annual, annual_nominal)
    gdp_q_path = dump("gdp_quarterly", quarters, quarterly_nominal)
    wage_path = dump("wage", wage_months, wage_nominal)

    # -- channel 3: a daily household survey through 2026-06 ---------------
    # Income tracks real GDP/cap. The field crew alternates between a poor and a
    # rich region every 30 days, which is exactly the composition artefact that
    # would otherwise show up as a spurious income cycle.
    # A separate directory: `local_dir` reads every file it finds, and the other
    # synthetic CSVs are not survey files.
    survey_dir = root / "survey"
    survey_dir.mkdir()
    survey_path = survey_dir / "survey.csv"
    days = pd.date_range("2022-01-01", "2026-06-25", freq="D")
    rows = []
    for i, day in enumerate(days):
        block = (i // 30) % 2
        region = "rich" if block else "poor"
        n = 40
        frac_year = (day.year - 2015) + (day.dayofyear - 1) / 365.25
        real_level = true_real_pc(np.array([frac_year]))[0] * 0.60
        # The region multiplier is the confound: raking must remove it.
        multiplier = 1.6 if block else 0.7
        month_cpi = cpi[months.get_loc(pd.Period(day, freq="M"))]
        nominal = real_level * multiplier * month_cpi / 100.0
        rows.append(
            pd.DataFrame(
                {
                    "interview_date": day,
                    "income": nominal * np.exp(rng.normal(0, 0.25, n)),
                    "wgt": rng.uniform(0.9, 1.1, n),
                    "region": region,
                }
            )
        )
    pd.concat(rows, ignore_index=True).to_csv(survey_path, index=False)

    config = CountryConfig.model_validate(
        {
            "iso3": "TST",
            "iso2": "TS",
            "name": "Testland",
            "currency": "TST",
            "gdp_quarterly": {
                "provider": "csv", "code": gdp_q_path, "measure": "nominal_gdp",
                "frequency": "Q", "unit": "lcu", "seasonally_adjusted": True,
            },
            "gdp_annual": {
                "provider": "csv", "code": gdp_a_path, "measure": "nominal_gdp",
                "frequency": "A", "unit": "lcu",
            },
            "population": {
                "provider": "csv", "code": pop_path, "measure": "population",
                "frequency": "A", "unit": "persons",
            },
            "cpi": {
                "provider": "csv", "code": cpi_path, "measure": "cpi",
                "frequency": "M", "unit": "index",
            },
            "wage_monthly": {
                "provider": "csv", "code": wage_path, "measure": "nominal_wage",
                "frequency": "M", "unit": "lcu",
            },
            "surveys": [
                {
                    "name": "Synthetic Household Survey",
                    "measure": "household_income",
                    "date_assignment": "interview_day",
                    "local_dir": str(survey_dir),
                    "file_format": "csv",
                    "value_column": "income",
                    "weight_column": "wgt",
                    "date_column": "interview_date",
                    "demographic_columns": ["region"],
                    "access_tier": "open",
                }
            ],
        }
    )

    truth = pd.Series(
        true_real_pc(annual.year - 2015),
        index=annual,
        name="true_real_pc",
    )
    return config, truth


@pytest.fixture(scope="module")
def stage1(synthetic):
    config, _ = synthetic
    return stage1_builder.build(config, as_of=AS_OF)


class TestStage1RecoversTheTruth:
    def test_annual_anchor_matches_the_known_real_path(self, stage1, synthetic):
        """The whole point: nominal / population / CPI must return the real level."""
        _, truth = synthetic
        recovered = stage1.annual_anchor
        common = recovered.index.intersection(truth.index)
        assert len(common) > 10
        error = (recovered.reindex(common) / truth.reindex(common) - 1).abs().max()
        assert error < 1e-9, f"worst relative error {error:.2e}"

    def test_base_year_level_is_the_true_level(self, stage1):
        assert stage1.annual_anchor[pd.Period("2015", freq="Y")] == pytest.approx(
            TRUE_REAL_PC_2015, rel=1e-9
        )

    def test_real_growth_is_recovered_not_nominal(self, stage1):
        """A pipeline that forgot to deflate would report ~7% (2% real + 5% prices)."""
        anchor = stage1.annual_anchor
        implied = (anchor.iloc[-1] / anchor.iloc[0]) ** (1 / (len(anchor) - 1)) - 1
        assert implied == pytest.approx(REAL_GROWTH, abs=1e-6)

    def test_daily_series_spans_and_is_smooth(self, stage1):
        daily = stage1.daily
        assert daily.index.freqstr == "D"
        assert len(daily) > 5000
        # No day-to-day jumps: BFL minimises squared second differences.
        assert float(np.abs(np.diff(daily.to_numpy(), n=2)).max()) < 0.01 * float(daily.mean())

    def test_deseasonalising_after_deflation_removes_the_cpi_season(self, stage1):
        """The CPI has a January bump. Deflating an already-adjusted GDP series by
        it reintroduces that season; re-adjusting afterwards must take it out."""
        monthly = stage1.monthly
        by_month = monthly.groupby(monthly.index.month).mean()
        detrended = by_month / by_month.mean()
        assert float(detrended.max() - detrended.min()) < 0.02

    def test_wage_channel_built_and_moment_matched(self, stage1):
        assert stage1.provenance["channels"]["monthly_wage"]["status"] == "built"
        assert stage1.wage_indicator is not None
        assert stage1.wage_match is not None
        assert stage1.wage_match.slope > 0

    def test_price_basis_is_recorded(self, stage1):
        assert stage1.price_basis.base_period == "2015"
        assert stage1.price_basis.currency == "TST"
        assert len(stage1.price_basis.fingerprint) == 16


class TestStage2:
    @pytest.fixture(scope="class")
    def stage2(self, synthetic, stage1):
        config, _ = synthetic
        return stage2_builder.build(
            config, stage1.daily, stage1.price_basis, stage1.deflator, as_of=AS_OF
        )

    def test_survey_builds_and_bridges(self, stage2):
        assert len(stage2.usable) == 1, [s.provenance for s in stage2.surveys]
        result = stage2.usable[0]
        assert result.bridge is not None and result.bridge.accepted
        assert result.bridge.slope > 0

    def test_raking_removed_the_field_crew_cycle(self, stage2):
        """The crew alternated rich/poor regions every 30 days. Unraked, that
        appears as a 30-day income cycle with an amplitude far larger than the
        real trend — and it looks exactly like a genuine economic swing."""
        series = stage2.usable[0].series
        variation = float(series.std() / series.mean())
        assert variation < 0.10, f"residual coefficient of variation {variation:.3f}"

    def test_survey_extends_past_stage1(self, stage2, stage1):
        """The survey's whole value is having data where national accounts do not."""
        assert stage2.usable[0].series.index.max() > stage1.daily.index.max()

    def test_diagnostics_report_sparsity_honestly(self, stage2):
        provenance = stage2.usable[0].provenance
        assert provenance["sparsity_points"] > 100
        assert provenance["sparsity_median_effective_n"] >= 30


class TestHarmonise:
    @pytest.fixture(scope="class")
    def nowcast(self, synthetic, stage1):
        config, _ = synthetic
        stage2 = stage2_builder.build(
            config, stage1.daily, stage1.price_basis, stage1.deflator, as_of=AS_OF
        )
        return harmoniser.harmonise(stage1, stage2, as_of=AS_OF)

    def test_extends_beyond_stage1(self, nowcast, stage1):
        assert nowcast.nowcast_from is not None
        assert nowcast.series.index.max() > stage1.daily.index.max()
        assert nowcast.provenance["nowcast_days"] > 30

    def test_does_not_run_far_past_the_last_real_observation(self, nowcast, synthetic, stage1):
        """An indicator is forward-filled to the run date; the nowcast must not be.

        Argentina found this the expensive way: the EPH ended June 2025 and the
        series ran to August 2026. Those 410 days were labelled `nowcast`, but the
        only input over them was one repeated value — indistinguishable in the
        output from a genuinely informed extension.
        """
        config, _ = synthetic
        stage2 = stage2_builder.build(
            config, stage1.daily, stage1.price_basis, stage1.deflator, as_of=AS_OF
        )
        last_observed = max(
            r.bridged.dropna().index.max() for r in stage2.usable if r.bridged is not None
        )
        if isinstance(last_observed, pd.Period):
            last_observed = last_observed.to_timestamp(how="end")
        overrun = (nowcast.series.index.max() - pd.Timestamp(last_observed)).days
        assert overrun <= 92, (
            f"nowcast runs {overrun} days past the last real observation; "
            "beyond one publication interval it is a forward-filled constant"
        )

    def test_uses_both_survey_and_wage_channels(self, nowcast):
        assert any("survey" in c for c in nowcast.channels_used), nowcast.channels_used
        assert "wage" in nowcast.channels_used, nowcast.channels_used

    def test_stage1_region_is_reported_unchanged(self, nowcast, stage1):
        """Indicators extend national accounts; they never overwrite them."""
        overlap = nowcast.series.index.intersection(stage1.daily.index)
        pd.testing.assert_series_equal(
            nowcast.series.reindex(overlap),
            stage1.daily.reindex(overlap),
            check_names=False,
        )

    def test_no_step_at_the_splice(self, nowcast):
        """A hard join puts a jump at the boundary that reads as an economic event
        and is purely an artefact of where the data happens to end."""
        joined_at = nowcast.nowcast_from
        before = nowcast.series[nowcast.series.index < joined_at].iloc[-1]
        after = nowcast.series[nowcast.series.index >= joined_at].iloc[0]
        assert abs(np.log(after / before)) < 0.005

    def test_the_extension_tracks_the_true_path(self, nowcast, synthetic):
        """The real assertion: the nowcast tail must land near the known truth.

        2% annual real growth means the true level on 2026-06-30 is recoverable
        in closed form, so this is a genuine accuracy check rather than a
        self-consistency one.
        """
        fractional_year = (2026 - 2015) + (pd.Timestamp("2026-06-30").dayofyear - 1) / 365.25
        expected = TRUE_REAL_PC_2015 * (1 + REAL_GROWTH) ** fractional_year
        actual = float(nowcast.series.iloc[-1])
        assert actual == pytest.approx(expected, rel=0.03), (
            f"nowcast {actual:,.0f} vs truth {expected:,.0f}"
        )

    def test_every_coefficient_respects_its_sign(self, nowcast):
        assert nowcast.fit is not None
        assert (nowcast.fit.coefficients >= 0).all()

    def test_no_observation_dated_after_the_run(self, nowcast):
        assert nowcast.series.index.max() <= AS_OF


class TestStaleIndicatorsCannotNowcast:
    """An indicator that stops before the anchor does must not produce a nowcast.

    This is the Germany case. SOEP-Core ships waves through 2022 while the German
    national accounts run to 2025Q2, so the survey is nearly three years *behind* the
    thing it is supposed to extend. Nothing upstream catches that: a 39-wave history
    correlates with Stage 1 almost perfectly, so the bridge accepts with a high R², the
    directional screen passes, and the ridge fits. `_to_daily` then forward-fills the
    survey to the run date, every causal feature over the tail is a constant, and
    `_splice` emits a flat path labelled `nowcast`.

    The output is indistinguishable from a real nowcast — same `source` column, same
    `indicators_used: 1` — which makes it worse than reporting nothing.
    """

    @staticmethod
    def _truncate(series: pd.Series, cutoff: pd.Timestamp) -> pd.Series:
        index = series.index
        stamps = (
            index.to_timestamp(how="end") if isinstance(index, pd.PeriodIndex)
            else pd.DatetimeIndex(index)
        )
        return series[stamps <= cutoff]

    @pytest.fixture(scope="class")
    def stale(self, synthetic, stage1):
        """The same pipeline, with every indicator cut off a year before the anchor."""
        import dataclasses

        config, _ = synthetic
        cutoff = stage1.daily.index.max() - pd.Timedelta(days=365)
        stage2 = stage2_builder.build(
            config, stage1.daily, stage1.price_basis, stage1.deflator, as_of=AS_OF
        )
        aged = dataclasses.replace(
            stage1,
            wage_indicator=self._truncate(stage1.wage_indicator, cutoff)
            if stage1.wage_indicator is not None
            else None,
        )
        surveys = [
            dataclasses.replace(s, bridged=self._truncate(s.bridged, cutoff))
            if s.bridged is not None
            else s
            for s in stage2.surveys
        ]
        return harmoniser.harmonise(
            aged, dataclasses.replace(stage2, surveys=surveys), as_of=AS_OF
        )

    def test_reports_stage1_only(self, stale):
        assert stale.provenance["indicators_used"] == 0
        # Set only once `_splice` has produced a tail, so its absence is the signal.
        assert stale.provenance.get("nowcast_days", 0) == 0
        assert "Stage 1 only" in stale.provenance["note"]

    def test_series_stops_where_the_anchor_stops(self, stale, stage1):
        """No fabricated tail: a flat extrapolation is not a nowcast."""
        assert stale.nowcast_from is None
        assert stale.series.index.max() == stage1.daily.index.max()

    def test_every_stale_channel_is_named_with_its_last_observation(self, stale):
        """The rejection has to say *why*, or the empty tail looks like a bug."""
        assert stale.channels_rejected, "stale indicators were dropped without a reason"
        for reason in stale.channels_rejected.values():
            assert "cannot extend the series" in reason, reason
            assert "last observation" in reason, reason

    def test_a_current_indicator_is_still_accepted(self, synthetic, stage1):
        """The guard must gate on staleness alone, not disable the channel."""
        config, _ = synthetic
        stage2 = stage2_builder.build(
            config, stage1.daily, stage1.price_basis, stage1.deflator, as_of=AS_OF
        )
        fresh = harmoniser.harmonise(stage1, stage2, as_of=AS_OF)
        assert fresh.provenance["indicators_used"] >= 1
        assert fresh.provenance["nowcast_days"] > 30
