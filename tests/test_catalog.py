"""The survey catalog: recording what exists, not just what the build can use.

Every `surveys: []` in this repo used to mean "nobody looked" and "nothing is
there" at once, and there was no way to tell which. These tests pin the
distinction: a catalog entry can describe a survey the pipeline will never touch,
and an empty catalog reads as *unscanned* rather than *empty*.
"""

from __future__ import annotations

import pytest

from realcast import catalog as catalog_report
from realcast.schemas import (
    CountryConfig,
    DateGranularity,
    Frequency,
    Measure,
    SeriesSpec,
    SurveyAccess,
    SurveyRecord,
    Unit,
)


def record(**overrides) -> SurveyRecord:
    base = dict(
        name="EPH",
        access=SurveyAccess.AUTO,
        evidence="probe_template: 34/34 periods returned zip magic bytes",
        configured=True,
        rounds=34,
        date_granularity=DateGranularity.QUARTER,
    )
    return SurveyRecord(**{**base, **overrides})


def config(records: list[SurveyRecord]) -> CountryConfig:
    series = dict(measure=Measure.NOMINAL_GDP, frequency=Frequency.ANNUAL, unit=Unit.LCU)
    return CountryConfig(
        iso3="ARG", iso2="AR", name="Argentina", currency="ARS",
        gdp_annual=SeriesSpec(provider="worldbank", code="NY.GDP.MKTP.CN", **series),
        population=SeriesSpec(
            provider="worldbank", code="SP.POP.TOTL", measure=Measure.POPULATION,
            frequency=Frequency.ANNUAL, unit=Unit.PERSONS,
        ),
        cpi=SeriesSpec(
            provider="dbnomics", code="X", measure=Measure.CPI,
            frequency=Frequency.MONTHLY, unit=Unit.INDEX,
        ),
        survey_catalog=records,
    )


class TestAccessGrading:
    def test_auto_means_no_human_needed(self):
        assert record().needs_human is False

    @pytest.mark.parametrize(
        "access", ["scrape_required", "registration", "request", "no_microdata", "unknown"]
    )
    def test_everything_else_needs_a_human(self, access):
        r = record(access=access, human_action="ask nicely", evidence="")
        assert r.needs_human is True

    def test_auto_without_evidence_is_rejected(self):
        # The costly false claim: a download run fired at a URL nobody tried.
        with pytest.raises(ValueError, match="cites no evidence"):
            record(evidence="")

    def test_human_access_without_steps_is_rejected(self):
        # "Registration required" with no steps has to be re-researched by whoever
        # picks it up, which is the same as not recording it.
        with pytest.raises(ValueError, match="names no human_action"):
            record(access="registration", evidence="", human_action="")

    def test_unconfigured_without_a_reason_is_rejected(self):
        with pytest.raises(ValueError, match="gives no reason"):
            record(configured=False, not_configured_reason="")


class TestFlags:
    def test_sparse_below_ten_rounds(self):
        r = record(rounds=5, configured=False, not_configured_reason="5 waves in 40 years")
        assert r.is_sparse
        assert any("SPARSE" in f for f in r.flags)

    def test_ten_rounds_is_not_sparse(self):
        assert record(rounds=10).is_sparse is False

    def test_unknown_round_count_is_not_claimed_sparse(self):
        # Absent evidence is not evidence of absence.
        assert record(rounds=None).is_sparse is False

    def test_year_only_dating_is_flagged(self):
        r = record(
            date_granularity="year", configured=False, not_configured_reason="year only"
        )
        assert any("DATE" in f for f in r.flags)

    def test_a_usable_survey_carries_no_flags(self):
        assert record().flags == []


class TestCatalogRecordsWhatSurveySpecCannot:
    def test_a_survey_with_no_microdata_is_still_recordable(self):
        # The whole point: SurveySpec cannot express this at all, so before the
        # catalog such a survey simply vanished from the record.
        r = record(
            name="ENAPROSS", access="no_microdata",
            human_action="Email MTEySS to ask whether a unit-record file exists at all",
            evidence="", configured=False,
            not_configured_reason="only PDF/XLSX result tables are published",
        )
        assert r.needs_human and not r.configured

    def test_wave_dated_survey_is_recordable(self):
        r = record(
            name="EDSA", access="request", human_action="Request via ODSA form", evidence="",
            date_granularity="wave", configured=False,
            not_configured_reason="no date variable finer than the wave",
        )
        assert r.date_granularity is DateGranularity.WAVE


class TestReport:
    def test_human_section_lists_the_action(self):
        text = catalog_report.render_country(config([
            record(),
            record(name="EDSA", access="request", evidence="",
                   human_action="Email ODSA with an institutional affiliation",
                   configured=False, not_configured_reason="request-only"),
        ]))
        assert "Human intervention needed" in text
        assert "Email ODSA with an institutional affiliation" in text
        assert "1 auto-downloadable" in text

    def test_unknown_access_is_not_reported_as_blocked(self):
        # "Nobody established the route" is not "a person is required". Merging them
        # overstates the remaining work and hides the cheapest wins.
        text = catalog_report.render_country(config([
            record(name="EAHU", access="unknown", evidence="",
                   human_action="try the INDEC legacy site", configured=False,
                   not_configured_reason="route not established"),
        ]))
        assert "Access route not established" in text
        assert "1 unestablished" in text
        assert "Blocked on a person" not in text

    def test_clean_country_says_so_explicitly(self):
        text = catalog_report.render_country(config([record()]))
        assert "Nothing. Every survey found is machine-fetchable" in text

    def test_blocked_surveys_sort_before_fetchable_ones(self):
        text = catalog_report.render_country(config([
            record(name="AAA_auto"),
            record(name="ZZZ_blocked", access="no_microdata", evidence="",
                   human_action="ask the ministry", configured=False,
                   not_configured_reason="none published"),
        ]))
        assert text.index("ZZZ_blocked") < text.index("AAA_auto")

    def test_empty_catalog_reads_as_unscanned_not_as_empty(self):
        text = catalog_report.render_country(config([]))
        assert "not the same as" in text
        assert "nobody has looked" in text

    def test_fleet_marks_unscanned_countries(self):
        text = catalog_report.render_fleet([config([]), config([record()])])
        assert "**not scanned**" in text
