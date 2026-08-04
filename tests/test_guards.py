"""The guards, the model constraints, and the enumerate-don't-generate rule.

Everything here exists because the corresponding mistake produces a plausible
number rather than an error."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from realcast.econ.deflate import Deflator
from realcast.guards import (
    IdentityViolation,
    PriceBasis,
    assert_no_future_leak,
    assert_not_producer_real,
    assert_positive,
    assert_same_price_basis,
)
from realcast.model import (
    backward_lag,
    causal_features,
    screen_directional,
    sign_constrained_ridge,
    trailing_mean,
)
from realcast.schemas import CountryConfig, Frequency, Measure, SeriesSpec, Unit
from realcast.sources.discover import new_since, DiscoveredFile


def cpi_series(bump: float = 0.0) -> pd.Series:
    index = pd.period_range("2015-01", "2026-01", freq="M")
    return pd.Series(100 * 1.02 ** (np.arange(len(index)) / 12) + bump, index=index)


class TestPriceBasis:
    def test_identical_bases_pass(self):
        basis = PriceBasis.of(Deflator.build(cpi_series(), "2015", "X/CPI"), "BRL")
        assert_same_price_basis(basis, basis, context="test")

    def test_different_cpi_source_raises(self):
        a = PriceBasis.of(Deflator.build(cpi_series(), "2015", "A/CPI"), "BRL")
        b = PriceBasis.of(Deflator.build(cpi_series(), "2015", "B/CPI"), "BRL")
        with pytest.raises(IdentityViolation, match="fingerprints differ"):
            assert_same_price_basis(a, b, context="test")

    def test_different_base_period_raises(self):
        a = PriceBasis.of(Deflator.build(cpi_series(), "2015", "X/CPI"), "BRL")
        b = PriceBasis.of(Deflator.build(cpi_series(), "2020", "X/CPI"), "BRL")
        with pytest.raises(IdentityViolation, match="base periods differ"):
            assert_same_price_basis(a, b, context="test")

    def test_different_currency_raises(self):
        deflator = Deflator.build(cpi_series(), "2015", "X/CPI")
        with pytest.raises(IdentityViolation, match="currencies differ"):
            assert_same_price_basis(
                PriceBasis.of(deflator, "BRL"), PriceBasis.of(deflator, "USD"), context="test"
            )

    def test_a_cpi_revision_is_caught(self):
        """A Stage 2 run against a Stage 1 built before a CPI revision is otherwise
        completely invisible."""
        a = PriceBasis.of(Deflator.build(cpi_series(), "2015", "X/CPI"), "BRL")
        b = PriceBasis.of(Deflator.build(cpi_series(bump=0.3), "2015", "X/CPI"), "BRL")
        with pytest.raises(IdentityViolation):
            assert_same_price_basis(a, b, context="test")


class TestProducerRealRejection:
    @pytest.mark.parametrize(
        "name",
        [
            "GDP chain linked volumes",
            "Gross domestic product, constant prices",
            "GDP at 2015 prices, volume measure",
            "Real, seasonally adjusted GDP",
        ],
    )
    def test_rejects_deflator_deflated_series(self, name):
        with pytest.raises(IdentityViolation, match="producer-deflated"):
            assert_not_producer_real(name, "")

    def test_accepts_nominal(self):
        assert_not_producer_real("GDP at current prices, national currency", "")


class TestSeriesSpecValidation:
    def test_usd_gdp_rejected(self):
        from realcast.sources import _load_worldbank

        spec = SeriesSpec(
            provider="worldbank",
            code="NY.GDP.MKTP.CD",
            measure=Measure.NOMINAL_GDP,
            frequency=Frequency.ANNUAL,
            unit=Unit.LCU,
        )
        with pytest.raises(ValueError, match="current US dollars"):
            _load_worldbank(spec, "BRA", refresh=False)

    def test_cpi_must_be_an_index(self):
        with pytest.raises(ValueError, match="unit=index"):
            SeriesSpec(
                provider="dbnomics",
                code="A/B/C",
                measure=Measure.CPI,
                frequency=Frequency.MONTHLY,
                unit=Unit.LCU,
            )

    def test_annual_cpi_rejected_as_the_cpi_channel(self):
        """Annual CPI cannot supply the within-year shape the pipeline needs."""
        annual_cpi = SeriesSpec(
            provider="worldbank",
            code="FP.CPI.TOTL",
            measure=Measure.CPI,
            frequency=Frequency.ANNUAL,
            unit=Unit.INDEX,
        )
        gdp_q = SeriesSpec(
            provider="dbnomics", code="A/B/C", measure=Measure.NOMINAL_GDP,
            frequency=Frequency.QUARTERLY, unit=Unit.LCU_MILLIONS,
        )
        gdp_a = SeriesSpec(
            provider="worldbank", code="NY.GDP.MKTP.CN", measure=Measure.NOMINAL_GDP,
            frequency=Frequency.ANNUAL, unit=Unit.LCU,
        )
        pop = SeriesSpec(
            provider="worldbank", code="SP.POP.TOTL", measure=Measure.POPULATION,
            frequency=Frequency.ANNUAL, unit=Unit.PERSONS,
        )
        with pytest.raises(ValueError, match="cpi must have frequency"):
            CountryConfig(
                iso3="BRA", iso2="BR", name="Brazil", currency="BRL",
                gdp_quarterly=gdp_q, gdp_annual=gdp_a, population=pop, cpi=annual_cpi,
            )

    def test_unit_scaling_reaches_plain_lcu(self):
        assert Unit.LCU_MILLIONS.lcu_scale == 1e6
        assert Unit.LCU_BILLIONS.lcu_scale == 1e9


class TestLeakAndPositivity:
    def test_future_dated_observation_raises(self):
        index = pd.date_range("2026-01-01", periods=10, freq="D")
        series = pd.Series(np.ones(10), index=index)
        with pytest.raises(IdentityViolation, match="dated after the run date"):
            assert_no_future_leak(series, pd.Timestamp("2026-01-05"), context="test")

    def test_nan_from_a_failed_join_is_caught(self):
        series = pd.Series([1.0, np.nan, 3.0], index=pd.date_range("2026-01-01", periods=3))
        with pytest.raises(IdentityViolation, match="non-positive or non-finite"):
            assert_positive(series, context="test")


class TestCausalTransforms:
    def test_trailing_mean_uses_no_future_values(self):
        series = pd.Series(np.arange(10.0), index=pd.date_range("2026-01-01", periods=10))
        ma = trailing_mean(series, 3)
        assert np.isnan(ma.iloc[0]) and np.isnan(ma.iloc[1])
        assert ma.iloc[2] == pytest.approx(1.0)  # mean(0,1,2)
        assert ma.iloc[-1] == pytest.approx(8.0)  # mean(7,8,9) — never 9,10,11

    def test_lag_is_backward(self):
        series = pd.Series([1.0, 2.0, 3.0], index=pd.date_range("2026-01-01", periods=3))
        assert backward_lag(series, 1).iloc[2] == pytest.approx(2.0)

    def test_no_feature_reaches_forward(self):
        """The whole predictor block must be computable at each date using only
        data available on that date."""
        series = pd.Series(
            np.linspace(1, 2, 60), index=pd.date_range("2026-01-01", periods=60), name="x"
        )
        full = causal_features(series)
        truncated = causal_features(series.iloc[:40])
        common = full.index.intersection(truncated.index)
        pd.testing.assert_frame_equal(
            full.loc[common].iloc[:35], truncated.loc[common].iloc[:35]
        )


class TestSignConstrainedRidge:
    def test_wrong_signed_coefficient_is_driven_to_exactly_zero(self):
        rng = np.random.default_rng(5)
        n = 200
        good = rng.normal(0, 1, n)
        bad = rng.normal(0, 1, n)
        target = pd.Series(2.0 * good - 1.5 * bad + rng.normal(0, 0.1, n))
        predictors = pd.DataFrame({"good": good, "bad": bad})

        fit = sign_constrained_ridge(
            predictors, target, signs={"good": 1, "bad": 1}, alpha=1.0
        )
        # Exactly zero, not shrunk toward zero: a clipped coefficient still
        # consumes variance that then gets misattributed elsewhere.
        assert fit.coefficients["bad"] == 0.0
        assert "bad" in fit.zeroed
        assert fit.coefficients["good"] > 0

    def test_correctly_signed_coefficients_survive(self):
        rng = np.random.default_rng(6)
        n = 200
        x = rng.normal(0, 1, n)
        target = pd.Series(3.0 * x + rng.normal(0, 0.1, n))
        fit = sign_constrained_ridge(pd.DataFrame({"x": x}), target, signs={"x": 1})
        assert fit.coefficients["x"] > 0
        assert fit.zeroed == []
        assert fit.r_squared > 0.9

    def test_directional_screen_drops_wrong_signed_predictors(self):
        n = 100
        index = pd.date_range("2026-01-01", periods=n)
        up = pd.Series(np.linspace(0, 1, n), index=index)
        predictors = pd.DataFrame({"with": up, "against": -up}, index=index)
        screen = screen_directional(predictors, up, expected_sign=1)
        assert screen.kept == ["with"]
        assert "wrong sign" in screen.dropped["against"]


class TestDiscoveryCacheKey:
    def test_revision_of_a_parsed_period_is_re_fetched(self):
        """A publisher re-releasing a revised period ships the same period under a
        new filename. Keying the cache on period alone would keep serving the
        superseded parse forever."""
        already = {"SURVEY_012024_20250815.zip"}
        available = [
            DiscoveredFile("SURVEY_012024_20250815.zip", "u", "2024Q1", "20250815"),
            DiscoveredFile("SURVEY_012024_20260324.zip", "u", "2024Q1", "20260324"),
        ]
        pending = new_since(available, already)
        assert [f.filename for f in pending] == ["SURVEY_012024_20260324.zip"]

    def test_optional_revision_suffix_matches_both_conventions(self):
        """The pattern must pin the period and treat decoration as optional — a
        publisher dropping its revision suffix otherwise makes whole years
        invisible while the run still reports success."""
        import re

        pattern = re.compile(r"SURVEY_(?P<q>\d{2})(?P<y>\d{4})(?:_\d+)?\.zip")
        assert pattern.search("SURVEY_012024_20250815.zip")  # old convention
        assert pattern.search("SURVEY_012025.zip")           # new convention
        assert pattern.search("SURVEY_012026.zip")

    def test_a_pattern_pinned_to_one_convention_is_the_bug(self):
        import re

        brittle = re.compile(r"SURVEY_(?P<q>\d{2})(?P<y>\d{4})_\d+\.zip")
        assert brittle.search("SURVEY_012024_20250815.zip")
        assert brittle.search("SURVEY_012025.zip") is None
