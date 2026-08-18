"""The economics core. Every test here targets a failure that is silent in
production: a benchmarking step that does not reconcile, a deflator on the wrong
base, an interpolation with a consistently signed bias. None of them raise on
their own, so they get asserted."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from realcast.econ.align import moment_match
from realcast.econ.deflate import Deflator
from realcast.econ.percapita import interpolate_population
from realcast.econ.tempdisagg import benchmark_error, boot_feibes_lisman, denton


@pytest.fixture
def cpi() -> pd.Series:
    """Monthly CPI, 2% a year with a January bump so seasonality is detectable."""
    index = pd.period_range("2015-01", "2026-06", freq="M")
    trend = 100 * 1.02 ** (np.arange(len(index)) / 12)
    season = 1 + 0.01 * (index.month == 1)
    return pd.Series(trend * season, index=index, name="cpi")


@pytest.fixture
def quarterly_indicator() -> pd.Series:
    index = pd.period_range("2015Q1", "2026Q1", freq="Q")
    values = 1000 * 1.03 ** (np.arange(len(index)) / 4) + np.sin(np.arange(len(index))) * 5
    return pd.Series(values, index=index, name="indicator")


class TestDeflator:
    def test_base_period_averages_to_100(self, cpi):
        deflator = Deflator.build(cpi, "2015", "TEST/CPI")
        base = deflator.monthly[deflator.monthly.index.year == 2015]
        assert base.mean() == pytest.approx(100.0)

    def test_missing_base_period_raises(self, cpi):
        with pytest.raises(ValueError, match="no observations in base period"):
            Deflator.build(cpi, "1999", "TEST/CPI")

    def test_fingerprint_changes_with_revision(self, cpi):
        original = Deflator.build(cpi, "2015", "TEST/CPI")
        revised = cpi.copy()
        revised.iloc[-1] *= 1.001
        assert Deflator.build(revised, "2015", "TEST/CPI").fingerprint != original.fingerprint

    def test_fingerprint_changes_with_base(self, cpi):
        a = Deflator.build(cpi, "2015", "TEST/CPI")
        b = Deflator.build(cpi, "2020", "TEST/CPI")
        assert a.fingerprint != b.fingerprint

    def test_flow_deflated_by_period_average_not_endpoint(self, cpi):
        """A quarter of output must be deflated at the quarter's average price."""
        deflator = Deflator.build(cpi, "2015", "TEST/CPI")
        nominal = pd.Series([100.0], index=pd.PeriodIndex(["2016Q1"], freq="Q"))
        real = deflator.deflate_flow(nominal, "Q")
        expected_cpi = deflator.monthly[["2016-01", "2016-02", "2016-03"]].mean()
        assert real.iloc[0] == pytest.approx(100.0 / expected_cpi * 100.0)

    def test_daily_cpi_anchored_mid_month(self, cpi):
        """Monthly CPI is a period average, so its timestamp is mid-month.

        Anchoring on the 1st would shift every deflated survey record by roughly
        half a month of inflation — systematic, and invisible per record.
        """
        deflator = Deflator.build(cpi, "2015", "TEST/CPI")
        daily = deflator.daily(pd.Timestamp("2016-01-01"), pd.Timestamp("2016-03-31"))
        february = deflator.monthly[pd.Period("2016-02", freq="M")]
        assert daily.loc["2016-02-15"] == pytest.approx(february, rel=1e-3)

    def test_records_deflated_at_own_date(self, cpi):
        deflator = Deflator.build(cpi, "2015", "TEST/CPI")
        values = pd.Series([1000.0, 1000.0])
        dates = pd.Series([pd.Timestamp("2016-06-15"), pd.Timestamp("2025-06-15")])
        real = deflator.deflate_records(values, dates)
        # Same nominal income, nine years of inflation apart: the later record
        # must deflate to a lower real value.
        assert real.iloc[1] < real.iloc[0]

    def test_gap_in_cpi_refuses_rather_than_extrapolates(self, cpi):
        deflator = Deflator.build(cpi, "2015", "TEST/CPI")
        nominal = pd.Series([100.0], index=pd.PeriodIndex(["2030Q1"], freq="Q"))
        with pytest.raises(ValueError, match="does not cover"):
            deflator.deflate_flow(nominal, "Q")

    def test_record_before_cpi_coverage_is_refused_not_backfilled(self, cpi):
        """The bug this pins: a record predating the CPI must not be deflated by a
        back-filled price level.

        Back-filling books every year of intervening inflation as zero and returns a
        number with an entirely plausible magnitude. It also makes the downstream
        finiteness check dead code, since bfill guarantees a finite factor.
        """
        deflator = Deflator.build(cpi, "2015", "TEST/CPI")  # coverage starts 2015-01
        values = pd.Series([1000.0, 1000.0])
        dates = pd.Series([pd.Timestamp("1995-06-15"), pd.Timestamp("2020-06-15")])
        with pytest.raises(ValueError, match="before the CPI's coverage"):
            deflator.deflate_records(values, dates)

    def test_records_inside_coverage_still_deflate(self, cpi):
        deflator = Deflator.build(cpi, "2015", "TEST/CPI")
        values = pd.Series([1000.0, 1000.0])
        dates = pd.Series([pd.Timestamp("2016-06-15"), pd.Timestamp("2024-06-15")])
        out = deflator.deflate_records(values, dates)
        assert out.notna().all()
        assert out.iloc[1] < out.iloc[0]

    def test_daily_cpi_is_not_backfilled(self, cpi):
        deflator = Deflator.build(cpi, "2015", "TEST/CPI")
        daily = deflator.daily(pd.Timestamp("2010-01-01"), pd.Timestamp("2016-01-01"))
        assert daily.loc["2010-06-01"] != daily.loc["2010-06-01"]  # NaN before coverage
        assert pd.notna(daily.loc["2015-06-01"])                    # present inside it


class TestDenton:
    def test_reconciles_to_every_annual_benchmark(self, quarterly_indicator):
        annual = pd.Series(
            [1200.0, 1260.0, 1300.0],
            index=pd.PeriodIndex(["2016", "2017", "2018"], freq="Y"),
        )
        indicator = pd.Series(
            quarterly_indicator.to_numpy(),
            index=quarterly_indicator.index.to_timestamp(how="end").normalize(),
        )
        fitted = denton(indicator, annual, high_freq="Q", aggregation="average")
        errors = benchmark_error(fitted, annual, high_freq="Q", aggregation="average")
        assert errors.abs().max() < 1e-9

    def test_preserves_sub_annual_shape(self):
        """Denton exists to keep the indicator's shape while moving its level.

        The indicator carries a pronounced within-year pattern and sits at half
        the annual benchmark's level, so a method that reconciled by flattening
        the series would still satisfy the benchmark and fail this.
        """
        periods = pd.period_range("2016Q1", "2018Q4", freq="Q")
        shape = np.array([0.85, 1.05, 0.95, 1.15] * 3)
        indicator = pd.Series(
            500 * shape * 1.02 ** (np.arange(len(periods)) / 4),
            index=periods.to_timestamp(how="end").normalize(),
        )
        annual = pd.Series(
            [1200.0, 1260.0, 1300.0], index=pd.PeriodIndex(["2016", "2017", "2018"], freq="Y")
        )

        fitted = denton(indicator, annual, high_freq="Q", aggregation="average")

        # Reconciled exactly...
        errors = benchmark_error(fitted, annual, high_freq="Q", aggregation="average")
        assert errors.abs().max() < 1e-9
        # ...and the quarter-to-quarter shape survived the level shift.
        original = np.log(indicator).diff().dropna()
        adjusted = np.log(fitted).diff().dropna()
        assert original.corr(adjusted) > 0.95

    def test_partial_period_is_not_constrained(self):
        """A year with only two quarters observed must not be forced to a full-year
        value — that would distort exactly the recent edge a nowcast reads."""
        index = pd.PeriodIndex(["2020Q1", "2020Q2"], freq="Q").to_timestamp(how="end").normalize()
        indicator = pd.Series([100.0, 105.0], index=index)
        annual = pd.Series([400.0], index=pd.PeriodIndex(["2020"], freq="Y"))
        with pytest.raises(ValueError, match="no low-frequency period is fully covered"):
            denton(indicator, annual, high_freq="Q", aggregation="average")

    def test_non_positive_indicator_refused(self):
        index = pd.period_range("2016Q1", "2017Q4", freq="Q").to_timestamp(how="end").normalize()
        indicator = pd.Series([10.0, -5.0] * 4, index=index)
        annual = pd.Series([10.0, 10.0], index=pd.PeriodIndex(["2016", "2017"], freq="Y"))
        with pytest.raises(ValueError, match="strictly positive"):
            denton(indicator, annual, high_freq="Q")


class TestBootFeibesLisman:
    def test_reconciles_and_is_smooth(self):
        quarterly = pd.Series(
            [100.0, 104.0, 103.0, 108.0, 110.0, 113.0, 112.0, 118.0],
            index=pd.period_range("2020Q1", "2021Q4", freq="Q"),
        )
        monthly_index = (
            pd.period_range("2020-01", "2021-12", freq="M").to_timestamp(how="end").normalize()
        )
        monthly = boot_feibes_lisman(
            quarterly, monthly_index, high_freq="M", aggregation="average"
        )

        errors = benchmark_error(monthly, quarterly, high_freq="M", aggregation="average")
        assert errors.abs().max() < 1e-9

        # Smoothness is the whole point: second differences must stay small
        # relative to the level, i.e. no kinks at quarter boundaries.
        second_diff = np.diff(monthly.to_numpy(), n=2)
        assert np.max(np.abs(second_diff)) < 0.05 * float(monthly.mean())

    def test_monthly_to_daily(self):
        monthly = pd.Series(
            np.linspace(100, 110, 12), index=pd.period_range("2024-01", "2024-12", freq="M")
        )
        daily_index = pd.date_range("2024-01-01", "2024-12-31", freq="D")
        daily = boot_feibes_lisman(monthly, daily_index, high_freq="D", aggregation="average")
        assert len(daily) == len(daily_index)
        errors = benchmark_error(daily, monthly, high_freq="D", aggregation="average")
        assert errors.abs().max() < 1e-8


class TestPopulation:
    def test_annual_round_trip_is_exact(self):
        """Interpolating an annual series onto its own annual index must return it
        unchanged. Anchoring the source at one convention (June 30) and evaluating
        the target at another (the exact period midpoint) leaves a 2.5-day offset
        that biases every value by a couple of days of growth — small, consistently
        signed, and invisible.
        """
        annual = pd.Series(
            [100.0, 121.0, 140.0], index=pd.PeriodIndex(["2020", "2021", "2022"], freq="Y")
        )
        round_tripped = interpolate_population(annual, annual.index)
        assert (round_tripped / annual - 1).abs().max() < 1e-12

    def test_log_linear_not_linear(self):
        """Population compounds. Linear interpolation sits below the true path for
        the whole interior of each year — a small but consistently signed bias."""
        annual = pd.Series([100.0, 121.0], index=pd.PeriodIndex(["2020", "2021"], freq="Y"))
        # Exactly halfway between the two mid-year anchors.
        halfway = interpolate_population(annual, pd.DatetimeIndex(["2021-01-01"])).iloc[0]
        geometric = np.sqrt(100.0 * 121.0)   # 110.0 — what log-linear gives
        arithmetic = 110.5                    # what plain linear would give
        assert abs(halfway - geometric) < abs(halfway - arithmetic)
        assert halfway == pytest.approx(geometric, rel=2e-3)

    def test_anchored_mid_year_not_january(self):
        annual = pd.Series([100.0, 200.0], index=pd.PeriodIndex(["2020", "2021"], freq="Y"))
        on_new_year = interpolate_population(annual, pd.DatetimeIndex(["2021-01-01"])).iloc[0]
        # Mid-year anchoring puts 1 January 2021 between the two values, not at
        # the 2021 value — which is what a 1-January anchor would wrongly give.
        assert 100.0 < on_new_year < 200.0
        assert on_new_year == pytest.approx(np.sqrt(100.0 * 200.0), rel=2e-3)

    def test_rejects_non_positive(self):
        annual = pd.Series([100.0, 0.0], index=pd.PeriodIndex(["2020", "2021"], freq="Y"))
        with pytest.raises(ValueError, match="strictly positive"):
            interpolate_population(annual, pd.DatetimeIndex(["2020-06-30"]))

    def test_usable_span_is_the_intersection_of_all_inputs(self):
        """Trimming to the CPI alone leaves years with a price index and no
        population, and the per-capita step then has nothing to divide by.

        This is the shape of the real USA failure: quarterly GDP from 1947, CPI from
        1955, World Bank population only from 1960.
        """
        from realcast.stage1 import trim_to_usable_coverage

        cpi_months = pd.period_range("1955-01", "2025-12", freq="M")
        deflator = Deflator.build(
            pd.Series(
                100 * 1.02 ** (np.arange(len(cpi_months)) / 12), index=cpi_months
            ),
            "2015",
            "TEST/CPI",
        )
        population = pd.Series(
            [1e8] * 66, index=pd.period_range("1960", "2025", freq="Y")
        )
        gdp = pd.Series(
            1.0, index=pd.period_range("1947Q1", "2025Q4", freq="Q")
        )

        trimmed = trim_to_usable_coverage(gdp, deflator, population, freq="Q")
        # Bounded below by population (1960), not by the CPI (1955).
        assert trimmed.index[0] == pd.Period("1960Q1", freq="Q")
        # And it now survives the per-capita step that previously raised.
        interpolate_population(population, trimmed.index)

    def test_backward_extrapolation_is_refused(self):
        """Reaching before the series starts invents demographic history, and the
        resulting per-capita level is wrong by however much population changed."""
        annual = pd.Series([50e6, 51e6], index=pd.PeriodIndex(["2020", "2021"], freq="Y"))
        with pytest.raises(ValueError, match="before the population series begins"):
            interpolate_population(annual, pd.DatetimeIndex(["1990-06-30"]))

    def test_forward_carry_is_allowed_and_measured(self):
        """Forward is different: population is published with a lag, so a nowcast
        legitimately runs a little past it. The distance is reported, not hidden."""
        from realcast.econ.percapita import forward_extrapolated_days

        annual = pd.Series([50e6, 51e6], index=pd.PeriodIndex(["2020", "2021"], freq="Y"))
        target = pd.DatetimeIndex(["2022-06-30"])
        carried = interpolate_population(annual, target)
        assert carried.iloc[0] == pytest.approx(51e6)  # held flat, not trended
        assert forward_extrapolated_days(annual, target) == pytest.approx(365, abs=3)


class TestMomentMatch:
    def test_matches_both_mean_and_sd(self):
        index = pd.period_range("2020-01", "2023-12", freq="M")
        rng = np.random.default_rng(0)
        source = pd.Series(rng.normal(50, 5, len(index)), index=index)
        target = pd.Series(rng.normal(1000, 80, len(index)), index=index)

        matched = moment_match(source, target).apply(source)
        assert matched.mean() == pytest.approx(target.mean(), rel=1e-9)
        assert matched.std(ddof=1) == pytest.approx(target.std(ddof=1), rel=1e-9)

    def test_short_overlap_refused(self):
        index = pd.period_range("2020-01", "2020-03", freq="M")
        a = pd.Series([1.0, 2.0, 3.0], index=index)
        with pytest.raises(ValueError, match="overlapping observations"):
            moment_match(a, a * 2)
