"""The survey layer: date assignment, raking, windowing, bridging.

The unifying concern is that a thin, non-random daily sample produces a series
that moves with *who was surveyed* rather than with income — and that this is
invisible in the output. These tests construct that exact confound and check it
gets removed."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from realcast.schemas import DateAssignment, Measure, SurveySpec
from realcast.survey.bridge import fit_bridge
from realcast.survey.observe import assign_dates
from realcast.survey.rake import effective_sample_size, rake, reference_margins
from realcast.survey.window import aggregate


def spec(**overrides) -> SurveySpec:
    base = dict(
        name="TestSurvey",
        measure=Measure.HOUSEHOLD_INCOME,
        date_assignment=DateAssignment.INTERVIEW_MONTH,
        file_format="csv",
        value_column="income",
        weight_column="wgt",
        date_column="year,month",
        access_tier="open",
    )
    return SurveySpec(**{**base, **overrides})


class TestDateAssignment:
    def test_month_survey_lands_mid_month(self):
        frame = pd.DataFrame({"year": [2025, 2025], "month": [3, 7]})
        dates = assign_dates(frame, spec())
        assert list(dates.dt.day) == [15, 15]
        assert list(dates.dt.month) == [3, 7]

    def test_avg_interview_day_is_honoured(self):
        frame = pd.DataFrame({"year": [2025], "month": [3]})
        dates = assign_dates(frame, spec(avg_interview_day=5))
        assert dates.iloc[0].day == 5

    def test_quarter_survey_lands_mid_quarter(self):
        frame = pd.DataFrame({"year": [2025, 2025], "q": [1, 4]})
        dates = assign_dates(
            frame,
            spec(date_assignment=DateAssignment.INTERVIEW_QUARTER, date_column="year,q"),
        )
        assert list(dates.dt.month) == [2, 11]

    def test_day_survey_uses_the_real_date(self):
        frame = pd.DataFrame({"d": ["2025-03-07", "2025-03-09"]})
        dates = assign_dates(
            frame, spec(date_assignment=DateAssignment.INTERVIEW_DAY, date_column="d")
        )
        assert list(dates.dt.day) == [7, 9]

    def test_day_assignment_without_date_column_is_rejected_at_config_time(self):
        with pytest.raises(ValueError, match="names no date_column"):
            spec(date_assignment=DateAssignment.INTERVIEW_DAY, date_column="")

    def test_consumption_survey_rejected(self):
        """Stage 2 needs income or wages; consumption cannot seed an income target."""
        with pytest.raises(ValueError, match="Stage 2 needs income or wages"):
            spec(measure=Measure.CPI)

    def test_missing_column_names_what_was_available(self):
        frame = pd.DataFrame({"YEAR": [2025], "MONTH": [3]})
        with pytest.raises(KeyError, match="YEAR"):
            assign_dates(frame, spec())


class TestRaking:
    def test_hits_the_reference_margins(self):
        rng = np.random.default_rng(1)
        pooled = pd.DataFrame(
            {"state": rng.choice(["A", "B", "C"], 900, p=[0.5, 0.3, 0.2])},
        )
        pooled["wgt"] = 1.0
        margins = reference_margins(pooled, ["state"], pooled["wgt"])

        # A window that badly over-samples state C.
        window = pd.DataFrame({"state": ["C"] * 60 + ["A"] * 20 + ["B"] * 20})
        window["wgt"] = 1.0
        result = rake(window, window["wgt"], margins)

        raked_share = result.weights.groupby(window["state"]).sum() / result.weights.sum()
        assert result.converged
        for level, target in margins["state"].items():
            assert raked_share[level] == pytest.approx(target, abs=1e-3)

    def test_removes_a_composition_induced_move(self):
        """The confound this module exists for.

        Two windows with identical within-state incomes, but the field crew moved
        from a poor state to a rich one. The raw mean jumps; the raked mean must not.
        """
        margins = {"state": pd.Series({"poor": 0.5, "rich": 0.5})}

        def window(n_poor: int, n_rich: int) -> pd.DataFrame:
            return pd.DataFrame(
                {
                    "state": ["poor"] * n_poor + ["rich"] * n_rich,
                    "income": [100.0] * n_poor + [300.0] * n_rich,
                    "wgt": [1.0] * (n_poor + n_rich),
                }
            )

        early, late = window(80, 20), window(20, 80)
        raw_jump = late["income"].mean() / early["income"].mean()

        raked = []
        for frame in (early, late):
            weights = rake(frame, frame["wgt"], margins).weights
            raked.append(np.average(frame["income"], weights=weights))
        raked_jump = raked[1] / raked[0]

        # 260/140: the artefact reads as incomes rising ~86% between windows.
        assert raw_jump == pytest.approx(260 / 140, rel=1e-6)
        assert raked_jump == pytest.approx(1.0, abs=0.01)  # removed

    def test_cumulative_adjustment_is_bounded(self):
        """One household must not be inflated into standing for a whole state.

        Reaching 50/50 from 999:1 needs a 999x correction. The bound is on each
        record's **cumulative** ratio to its original weight — bounding only the
        per-iteration step bounds nothing, since four passes of a 10x cap compound
        to 10,000x.
        """
        margins = {"state": pd.Series({"A": 0.5, "B": 0.5})}
        window = pd.DataFrame({"state": ["A"] * 999 + ["B"], "wgt": [1.0] * 1000})
        result = rake(window, window["wgt"], margins, trim=10.0)

        ratio = result.weights / window["wgt"]
        assert ratio.max() <= 10.0 * (1 + 1e-9)
        assert ratio.min() >= 0.1 * (1 - 1e-9)
        # The margins genuinely cannot be matched here, and that is reported
        # rather than the window being passed off as balanced.
        assert not result.converged
        assert result.max_margin_error > 0.1

    def test_mild_skew_still_converges_under_the_bound(self):
        margins = {"state": pd.Series({"A": 0.5, "B": 0.5})}
        window = pd.DataFrame({"state": ["A"] * 700 + ["B"] * 300, "wgt": [1.0] * 1000})
        result = rake(window, window["wgt"], margins, trim=10.0)
        assert result.converged
        share = result.weights.groupby(window["state"]).sum() / result.weights.sum()
        assert share["A"] == pytest.approx(0.5, abs=1e-3)

    def test_missing_dimension_is_skipped_not_fatal(self):
        margins = {"absent_column": pd.Series({"x": 1.0})}
        window = pd.DataFrame({"state": ["A", "B"], "wgt": [1.0, 1.0]})
        result = rake(window, window["wgt"], margins)
        assert result.dimensions == []


class TestEffectiveSampleSize:
    def test_equals_n_for_equal_weights(self):
        assert effective_sample_size(pd.Series([1.0] * 50)) == pytest.approx(50.0)

    def test_collapses_when_weights_concentrate(self):
        """800 rows whose weight sits in a handful carry a handful of rows'
        information. A gate on raw row count would wave this through."""
        weights = pd.Series([1.0] * 795 + [10_000.0] * 5)
        assert effective_sample_size(weights) < 20
        assert len(weights) == 800


class TestWindowAggregation:
    @staticmethod
    def records(days: int = 240, per_day: int = 40) -> pd.DataFrame:
        rng = np.random.default_rng(7)
        dates = pd.date_range("2025-01-01", periods=days, freq="D").repeat(per_day)
        n = len(dates)
        trend = np.linspace(0, 0.2, n)
        return pd.DataFrame(
            {
                "observed_on": dates,
                "real_value": np.exp(np.log(1000) + trend + rng.normal(0, 0.3, n)),
                "weight": rng.uniform(0.8, 1.2, n),
                "state": rng.choice(["A", "B"], n),
            }
        )

    def test_produces_a_series_with_diagnostics(self):
        series, diagnostics = aggregate(
            self.records(), demographic_columns=["state"], min_effective_n=25
        )
        assert not series.empty
        assert {"records", "effective_n", "window_days"} <= set(diagnostics.columns)
        assert (diagnostics["effective_n"] >= 25).all()

    def test_windows_are_trailing_not_centred(self):
        """A centred window would use future fieldwork to date today's estimate —
        flattering in backtest, wrong live, and invisible unless checked."""
        frame = self.records(days=120)
        series, _ = aggregate(frame, min_window_days=30, min_effective_n=25)
        # A late spike must not move any earlier point.
        spiked = frame.copy()
        tail = spiked["observed_on"] >= spiked["observed_on"].max() - pd.Timedelta(days=5)
        spiked.loc[tail, "real_value"] *= 5
        spiked_series, _ = aggregate(spiked, min_window_days=30, min_effective_n=25)

        cutoff = frame["observed_on"].max() - pd.Timedelta(days=40)
        before = series[series.index < cutoff]
        after = spiked_series.reindex(before.index)
        pd.testing.assert_series_equal(before, after, check_names=False)

    def test_too_thin_emits_nothing_rather_than_noise(self):
        thin = pd.DataFrame(
            {
                "observed_on": pd.to_datetime(["2025-01-01", "2025-06-01"]),
                "real_value": [1000.0, 1100.0],
                "weight": [1.0, 1.0],
            }
        )
        series, _ = aggregate(thin, min_effective_n=30)
        assert series.empty

    def test_geometric_mean_resists_the_top_tail(self):
        base = pd.DataFrame(
            {
                "observed_on": pd.to_datetime(["2025-03-01"] * 100),
                "real_value": [1000.0] * 100,
                "weight": [1.0] * 100,
            }
        )
        with_outlier = base.copy()
        with_outlier.loc[0, "real_value"] = 10_000_000.0

        a, _ = aggregate(base, min_effective_n=50, trim_quantile=0.0)
        b, _ = aggregate(with_outlier, min_effective_n=50, trim_quantile=0.0)
        # One billionaire in a hundred households must not move the typical
        # household's income by more than a few percent.
        assert b.iloc[0] / a.iloc[0] < 1.15


class TestBridge:
    @staticmethod
    def pair(n: int = 120, noise: float = 0.02, sign: int = 1):
        index = pd.date_range("2020-01-31", periods=n, freq="ME")
        rng = np.random.default_rng(3)
        survey = pd.Series(np.exp(np.linspace(0, 0.3, n)) * 1000, index=index)
        target = pd.Series(
            np.exp(sign * np.linspace(0, 0.3, n) + rng.normal(0, noise, n)) * 50_000,
            index=index,
        )
        return survey, target

    def test_accepts_a_real_relationship(self):
        survey, target = self.pair()
        bridge = fit_bridge(survey, target)
        assert bridge.accepted, bridge.verdict
        assert bridge.slope > 0

    def test_maps_survey_onto_target_scale(self):
        survey, target = self.pair()
        bridged = fit_bridge(survey, target).apply(survey)
        assert abs(np.log(bridged.mean() / target.mean())) < 0.05

    def test_rejects_short_overlap(self):
        survey, target = self.pair(n=10)
        bridge = fit_bridge(survey, target)
        assert not bridge.accepted
        assert "overlap" in bridge.verdict

    def test_rejects_wrong_signed_slope(self):
        """Income and real GDP/cap move together. A negative fit is noise, not a
        discovery, and must not ship with an inverted sign."""
        survey, target = self.pair(sign=-1)
        bridge = fit_bridge(survey, target)
        assert not bridge.accepted
        assert "move together" in bridge.verdict

    def test_rejects_a_relationship_with_no_explanatory_power(self):
        index = pd.date_range("2020-01-31", periods=120, freq="ME")
        rng = np.random.default_rng(11)
        survey = pd.Series(np.exp(rng.normal(0, 0.3, 120)) * 1000, index=index)
        target = pd.Series(np.exp(rng.normal(0, 0.3, 120)) * 50_000, index=index)
        assert not fit_bridge(survey, target).accepted

    def test_rejected_bridge_cannot_be_applied(self):
        survey, target = self.pair(n=10)
        bridge = fit_bridge(survey, target)
        with pytest.raises(ValueError, match="rejected bridge"):
            bridge.apply(survey)
