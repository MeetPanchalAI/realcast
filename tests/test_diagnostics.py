"""Tests for the twelve gaps an external diagnostic identified.

Grouped by the question each answers, so a future reader can tell what a failure
here would actually mean.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from realcast import panel as panel_schema
from realcast.provenance import FetchAttempt, FetchLog, Vintage, VintageStore, hosts_referenced
from realcast.runstate import CountryState, RunState, config_digest
from realcast.schemas import (
    DateAssignment,
    IncomeBasis,
    IncomeUnit,
    Measure,
    ReferencePeriod,
    SurveySpec,
)
from realcast.sources import cache as http_cache
from realcast.validate import (
    check_gaps,
    check_level_break,
    check_year_over_year,
    compare_sources,
    validate_series,
)


def series(values, freq="Y", start="2000"):
    idx = pd.period_range(start, periods=len(values), freq=freq)
    return pd.Series(values, index=idx, dtype=float)


# --------------------------------------------------------------------------
# Q8 — vintage and revision detection
# --------------------------------------------------------------------------

class TestVintage:
    def test_captures_both_dates_separately(self):
        v = Vintage.of(
            series([1.0, 2.0]),
            code="X/Y/Z",
            provider="dbnomics",
            source_updated="2025-08-25",
            harvested_at="2025-08-26T03:17:14Z",
        )
        assert v.source_updated == "2025-08-25"
        assert v.harvested_at == "2025-08-26T03:17:14Z"
        assert v.observations == 2

    def test_unchanged_series_reports_no_change(self):
        a = Vintage.of(series([1.0, 2.0]), code="c", provider="p")
        b = Vintage.of(series([1.0, 2.0]), code="c", provider="p")
        assert b.describe_change(a) is None

    def test_appended_period_is_extended_not_revised(self):
        a = Vintage.of(series([1.0, 2.0]), code="c", provider="p")
        b = Vintage.of(series([1.0, 2.0, 3.0]), code="c", provider="p")
        change = b.describe_change(a)
        assert change["change"] == "extended"

    def test_restated_history_is_revised(self):
        a = Vintage.of(series([1.0, 2.0]), code="c", provider="p")
        b = Vintage.of(series([1.0, 2.5]), code="c", provider="p")
        change = b.describe_change(a)
        assert change["change"] == "revised"

    def test_silent_restatement_is_flagged(self):
        """Values changed while the reported release date did not — the case that
        is otherwise completely invisible."""
        a = Vintage.of(series([1.0, 2.0]), code="c", provider="p", source_updated="2025-01-01")
        b = Vintage.of(series([1.0, 9.9]), code="c", provider="p", source_updated="2025-01-01")
        change = b.describe_change(a)
        assert change["change"] == "revised"
        assert change["silent_restatement"] is True

    def test_withdrawn_periods_are_shortened(self):
        a = Vintage.of(series([1.0, 2.0, 3.0]), code="c", provider="p")
        b = Vintage.of(series([1.0, 2.0]), code="c", provider="p")
        assert b.describe_change(a)["change"] == "shortened"

    def test_store_round_trips_and_detects(self, tmp_path):
        path = tmp_path / "v.json"
        store = VintageStore(path)
        first = Vintage.of(series([1.0]), code="c", provider="p")
        assert store.record(first) is None
        store.save()

        reopened = VintageStore(path)
        revised = Vintage.of(series([2.0]), code="c", provider="p")
        change = reopened.record(revised)
        assert change is not None and change["change"] == "revised"

    def test_corrupt_store_does_not_crash_the_build(self, tmp_path):
        path = tmp_path / "v.json"
        path.write_text("{not json", encoding="utf-8")
        assert VintageStore(path).previous("anything") is None


# --------------------------------------------------------------------------
# Q9 — definitional metadata
# --------------------------------------------------------------------------

class TestDefinition:
    def base(self, **kw) -> SurveySpec:
        args = dict(
            name="S",
            measure=Measure.HOUSEHOLD_INCOME,
            date_assignment=DateAssignment.INTERVIEW_MONTH,
            file_format="csv",
            value_column="inc",
            date_column="y,m",
            access_tier="open",
        )
        return SurveySpec(**{**args, **kw})

    def test_definition_names_the_statistic_computed(self):
        """'household income' alone does not say mean or median, and the two differ
        by 20-30% in most income distributions."""
        d = self.base().definition
        assert d["statistic"] == "weighted_geometric_mean"

    def test_definition_carries_basis_unit_and_reference_period(self):
        d = self.base(
            income_basis=IncomeBasis.NET,
            income_unit=IncomeUnit.EQUIVALIZED,
            reference_period=ReferencePeriod.MONTHLY,
        ).definition
        assert d["income_basis"] == "net"
        assert d["income_unit"] == "equivalized"
        assert d["reference_period"] == "monthly"

    def test_unknown_is_recorded_not_omitted(self):
        d = self.base().definition
        assert d["income_basis"] == "unknown"

    def test_day_dated_survey_with_annual_reference_period_is_rejected(self):
        """A survey asking about last year's income cannot be a daily observation:
        the value would be dated up to twelve months after it was earned."""
        with pytest.raises(ValueError, match="incompatible"):
            self.base(
                date_assignment=DateAssignment.INTERVIEW_DAY,
                date_column="d",
                reference_period=ReferencePeriod.ANNUAL,
            )

    def test_month_dated_annual_reference_is_allowed(self):
        spec = self.base(reference_period=ReferencePeriod.ANNUAL)
        assert spec.reference_period is ReferencePeriod.ANNUAL


# --------------------------------------------------------------------------
# Q6 — retry and backoff
# --------------------------------------------------------------------------

class TestRetry:
    def test_retryable_statuses_cover_429_and_5xx(self):
        for code in (429, 500, 502, 503, 504, 408):
            assert code in http_cache.RETRYABLE_STATUS
        # 4xx that will never succeed on retry must not consume the rate limit.
        for code in (400, 401, 403, 404):
            assert code not in http_cache.RETRYABLE_STATUS

    def test_backoff_grows_and_is_capped(self):
        waits = [http_cache._backoff_seconds("http://x/y", a, None) for a in range(1, 8)]
        assert waits == sorted(waits)
        assert max(waits) <= http_cache.MAX_BACKOFF_SECONDS

    def test_backoff_is_deterministic(self):
        """Jitter is hashed from (url, attempt), not drawn from an RNG — otherwise
        it puts non-determinism into a pipeline whose guarantee is exact reruns."""
        a = http_cache._backoff_seconds("http://example/a", 2, None)
        b = http_cache._backoff_seconds("http://example/a", 2, None)
        assert a == b

    def test_jitter_still_separates_different_urls(self):
        a = http_cache._backoff_seconds("http://example/a", 2, None)
        b = http_cache._backoff_seconds("http://example/b", 2, None)
        assert a != b

    def test_retry_after_header_wins_over_backoff(self):
        """The server is the only party that knows when its own limit resets."""
        assert http_cache._backoff_seconds("http://x/y", 1, "7") == pytest.approx(7.0)

    def test_malformed_retry_after_falls_back(self):
        wait = http_cache._backoff_seconds("http://x/y", 1, "Wed, 21 Oct 2026 07:28:00 GMT")
        assert 0 < wait <= http_cache.MAX_BACKOFF_SECONDS


# --------------------------------------------------------------------------
# Q18 — the fetch log records attempts, not just successes
# --------------------------------------------------------------------------

class TestFetchLog:
    def test_records_failures_and_retries(self):
        log = FetchLog()
        log.record(FetchAttempt(url="u1", outcome="ok", status=200, bytes_=10))
        log.record(FetchAttempt(url="u2", outcome="retry", status=429))
        log.record(FetchAttempt(url="u2", outcome="failed", status=429, error="gave up"))
        summary = log.summary()
        assert summary["requests_attempted"] == 3
        assert summary["retries"] == 1
        assert summary["failures"][0]["url"] == "u2"

    def test_archived_as_jsonl(self, tmp_path):
        log = FetchLog()
        log.record(FetchAttempt(url="u", outcome="cache_hit", bytes_=5))
        path = tmp_path / "fetch.jsonl"
        log.write_jsonl(path)
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        assert rows[0]["outcome"] == "cache_hit"
        assert rows[0]["bytes"] == 5  # renamed from the reserved-looking bytes_

    def test_hosts_referenced(self):
        assert hosts_referenced(
            "https://api.worldbank.org/v2/x", "https://api.db.nomics.world/y", ""
        ) == ["api.db.nomics.world", "api.worldbank.org"]


# --------------------------------------------------------------------------
# Q12 — validation layer
# --------------------------------------------------------------------------

class TestValidation:
    def test_isolated_jump_is_an_error(self):
        """A single discontinuity with ordinary neighbours is a units error."""
        values = [100.0 * 1.02**i for i in range(10)]
        values += [v * 1000 for v in (100.0 * 1.02**i for i in range(10, 20))]
        report = check_year_over_year(series(values), name="s", periods_per_year=1)
        assert not report.ok
        assert "isolated" in report.errors[0].message
        assert "redenomination" in report.errors[0].message

    def test_sustained_hyperinflation_is_a_warning_not_an_error(self):
        """Brazil 1988-95 really did run at 600-2600% a year. Calling that a units
        error is what this check did before, 88 times over for one country."""
        values = [100.0]
        for _ in range(8):
            values.append(values[-1] * 12)   # ~1100% a year, sustained
        for _ in range(8):
            values.append(values[-1] * 1.05)  # then normalises
        report = check_year_over_year(series(values), name="s", periods_per_year=1)
        assert report.ok, [f.message for f in report.errors]
        assert any("sustained extreme" in f.message for f in report.findings)

    def test_thresholds_are_symmetric_in_logs(self):
        """A halving and a doubling are the same distance from no change; a
        percentage threshold treats them as -50% and +100%."""
        halving = check_year_over_year(series([100.0, 50.0]), name="s", periods_per_year=1)
        doubling = check_year_over_year(series([100.0, 200.0]), name="s", periods_per_year=1)
        assert len(halving.findings) == len(doubling.findings) == 1

    def test_ordinary_growth_is_not_flagged(self):
        smooth = series([100 * 1.03**i for i in range(20)])
        assert check_year_over_year(smooth, name="s", periods_per_year=1).findings == []

    def test_level_break_uses_a_trailing_window(self):
        """A centred window lets the jump inflate its own reference volatility and
        hide itself."""
        values = [100 * 1.001**i for i in range(40)]
        values[30] *= 1.8
        report = check_level_break(series(values, freq="M", start="2020-01"), name="s")
        assert any(f.check == "level_break" for f in report.findings)

    def test_interior_gap_flagged_but_edge_lag_is_not(self):
        full = series([1.0] * 6, freq="Q", start="2020Q1")
        assert check_gaps(full, name="s", freq="Q").findings == []
        with_hole = full.drop(full.index[3])
        assert check_gaps(with_hole, name="s", freq="Q").findings != []

    def test_report_is_structured_and_serialisable(self):
        report = validate_series(series([100.0, 101.0]), name="s", freq="Y")
        payload = report.to_dict()
        assert set(payload["counts"]) == {"info", "warning", "error"}
        json.dumps(payload)  # must survive going into provenance


# --------------------------------------------------------------------------
# Q10 — two-source conflict
# --------------------------------------------------------------------------

class TestCrossSource:
    def test_agreement_within_tolerance(self):
        a = series([100.0, 102.0, 104.0])
        conflict = compare_sources(a, a * 1.005, channel="gdp_annual",
                                   primary_code="A", secondary_code="B")
        assert "agree" in conflict.verdict
        assert conflict.overlap == 3

    def test_level_gap_with_tracking_shape_is_diagnosed_as_vintage(self):
        """Same shape, different level: a base-year or vintage difference, not a
        measurement disagreement. Worth reporting, not alarming."""
        a = series([100.0 * 1.02**i for i in range(30)])
        conflict = compare_sources(a, a * 1.12, channel="gdp_annual",
                                   primary_code="A", secondary_code="B")
        assert "CONFLICT" in conflict.verdict
        assert "different vintage or base year" in conflict.verdict

    def test_shape_disagreement_is_the_serious_conflict(self):
        rng = np.random.default_rng(0)
        a = series([100.0 * 1.02**i for i in range(40)])
        b = series(list(100 * np.exp(rng.normal(0, 0.4, 40))))
        conflict = compare_sources(a, b, channel="gdp_annual",
                                   primary_code="A", secondary_code="B")
        assert "CONFLICT" in conflict.verdict
        assert "disagree on shape" in conflict.verdict

    def test_both_sources_are_recorded_and_neither_blended(self):
        a, b = series([100.0, 102.0]), series([120.0, 122.0])
        conflict = compare_sources(a, b, channel="gdp_annual",
                                   primary_code="PRIMARY", secondary_code="SECONDARY")
        payload = conflict.to_dict()
        assert payload["primary_code"] == "PRIMARY"
        assert payload["secondary_code"] == "SECONDARY"
        # No blended value anywhere: an average matches neither agency's figure.
        assert "blended" not in payload and "combined" not in payload
        assert "Primary retained" in conflict.verdict

    def test_no_overlap_says_so_rather_than_agreeing(self):
        a = series([100.0], start="2000")
        b = series([100.0], start="2020")
        conflict = compare_sources(a, b, channel="c", primary_code="A", secondary_code="B")
        assert conflict.overlap == 0
        assert "cannot be compared" in conflict.verdict


# --------------------------------------------------------------------------
# Q16 — declared panel schema
# --------------------------------------------------------------------------

class TestPanelSchema:
    def valid(self) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "iso3": ["BRA", "BRA"],
                "date": pd.to_datetime(["2025-01-01", "2025-01-02"]),
                "real_gdp_pc_lcu": [35000.0, 35010.0],
                "source": ["stage1", "nowcast"],
                "currency": ["BRL", "BRL"],
                "cpi_base_period": ["2015", "2015"],
                "cpi_fingerprint": ["abc123", "abc123"],
            }
        )

    def test_valid_panel_passes(self):
        panel_schema.validate(panel_schema.coerce(self.valid()))

    def test_missing_column_rejected(self):
        with pytest.raises(panel_schema.SchemaViolation, match="missing required"):
            panel_schema.coerce(self.valid().drop(columns=["currency"]))

    def test_undeclared_column_rejected(self):
        frame = panel_schema.coerce(self.valid())
        frame["surprise"] = 1
        with pytest.raises(panel_schema.SchemaViolation, match="undeclared column"):
            panel_schema.validate(frame)

    def test_duplicate_primary_key_rejected(self):
        frame = self.valid()
        frame.loc[1, "date"] = frame.loc[0, "date"]
        with pytest.raises(panel_schema.SchemaViolation, match="duplicated"):
            panel_schema.validate(panel_schema.coerce(frame))

    def test_unknown_source_value_rejected(self):
        frame = self.valid()
        frame.loc[0, "source"] = "guessed"
        with pytest.raises(panel_schema.SchemaViolation, match="unexpected value"):
            panel_schema.validate(panel_schema.coerce(frame))

    def test_mixed_price_basis_within_a_country_rejected(self):
        """Rows on two CPI bases are not comparable even to each other."""
        frame = self.valid()
        frame.loc[1, "cpi_base_period"] = "2020"
        with pytest.raises(panel_schema.SchemaViolation, match="varies within"):
            panel_schema.validate(panel_schema.coerce(frame))

    def test_non_positive_level_rejected(self):
        frame = self.valid()
        frame.loc[0, "real_gdp_pc_lcu"] = 0.0
        with pytest.raises(panel_schema.SchemaViolation, match="non-positive"):
            panel_schema.validate(panel_schema.coerce(frame))

    def test_write_emits_schema_alongside_data(self, tmp_path):
        path = tmp_path / "panel.csv"
        panel_schema.write(self.valid(), path)
        assert path.exists()
        schema = json.loads((tmp_path / "panel_schema.json").read_text())
        assert schema["primary_key"] == ["iso3", "date"]
        assert {c["name"] for c in schema["columns"]} == set(panel_schema.REQUIRED)

    def test_empty_panel_is_correctly_typed(self):
        panel_schema.validate(panel_schema.empty_panel())


# --------------------------------------------------------------------------
# Q17 — resume after a crash
# --------------------------------------------------------------------------

class TestRunState:
    def test_completed_country_is_skipped(self, tmp_path):
        state = RunState(tmp_path / "s.json", pd.Timestamp("2026-06-30"))
        state.record(CountryState(iso3="BRA", status="built", config_digest="d1", rows=10))
        reopened = RunState(tmp_path / "s.json", pd.Timestamp("2026-06-30"))
        assert reopened.should_skip("BRA", "d1") is not None

    def test_failed_country_is_retried(self, tmp_path):
        """A failure is usually transient; refusing to retry makes one bad minute
        permanent for the rest of the day."""
        state = RunState(tmp_path / "s.json", pd.Timestamp("2026-06-30"))
        state.record(CountryState(iso3="MEX", status="failed", config_digest="d1", error="429"))
        assert state.should_skip("MEX", "d1") is None

    def test_changed_config_invalidates_the_checkpoint(self, tmp_path):
        """Skipping a country whose sources you just fixed is the most confusing
        possible failure."""
        state = RunState(tmp_path / "s.json", pd.Timestamp("2026-06-30"))
        state.record(CountryState(iso3="POL", status="built", config_digest="OLD"))
        assert state.should_skip("POL", "NEW") is None

    def test_different_as_of_starts_fresh(self, tmp_path):
        state = RunState(tmp_path / "s.json", pd.Timestamp("2026-06-30"))
        state.record(CountryState(iso3="ZAF", status="built", config_digest="d1"))
        tomorrow = RunState(tmp_path / "s.json", pd.Timestamp("2026-07-01"))
        assert tomorrow.should_skip("ZAF", "d1") is None

    def test_corrupt_state_starts_fresh_rather_than_crashing(self, tmp_path):
        path = tmp_path / "s.json"
        path.write_text("{broken", encoding="utf-8")
        assert RunState(path, pd.Timestamp("2026-06-30")).should_skip("BRA", "d") is None

    def test_config_digest_tracks_content(self, tmp_path):
        path = tmp_path / "c.yaml"
        path.write_text("a: 1", encoding="utf-8")
        first = config_digest(path)
        path.write_text("a: 2", encoding="utf-8")
        assert config_digest(path) != first
        assert config_digest(tmp_path / "absent.yaml") == "absent"
