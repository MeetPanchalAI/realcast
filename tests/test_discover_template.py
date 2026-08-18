"""URL-template discovery: constructing period URLs without inventing periods.

The rule these tests defend is not "never construct a URL" — that ban cost us
Argentina, whose EPH is open and regular but whose publisher serves no directory
index anywhere. The rule is "never claim a file exists without evidence from the
publisher", and the evidence is the response *body*.

That distinction is the whole point: INDEC answers a missing file with `200 OK`
and an HTML page, so a status-code check would happily report every quarter of
the next decade as published.
"""

from __future__ import annotations

import pytest

from realcast.schemas import DateAssignment, Measure, SurveySpec
from realcast.sources import discover
from realcast.sources.discover import _expand_year, _period_label, period_urls, probe_url

ZIP = b"PK\x03\x04\x14\x00\x00\x00"
SOFT_404 = b"<!DOCTYPE html><html><head><title>INDEC</title></head>"


@pytest.fixture
def responses(monkeypatch):
    """Drive probe_url from a table of canned responses."""
    table: dict[str, tuple[int, str, bytes]] = {}

    def fake_head(url, *, n=512, refresh=False):
        return table.get(url, (200, "text/html", SOFT_404))

    monkeypatch.setattr(discover.cache, "head_bytes", fake_head)
    return table


class TestTwoDigitYears:
    """`t324.zip` forces a two-digit capture; year 24 AD is not a plausible parse."""

    def test_two_digit_year_becomes_this_century(self):
        assert _expand_year("24") == 2024
        assert _expand_year("03") == 2003

    def test_two_digit_year_above_the_pivot_is_last_century(self):
        assert _expand_year("99") == 1999
        assert _expand_year("70") == 1970

    def test_four_digit_years_pass_through(self):
        assert _expand_year("2024") == 2024
        assert _expand_year("1996") == 1996

    def test_period_label_no_longer_emits_year_zero(self):
        # The regression: a 2-digit capture used to render as '0024Q3', which sorts
        # before every real period and reads as a date in antiquity.
        assert _period_label({"y": "24", "q": "3"}) == "2024Q3"
        assert _period_label({"y": "03", "m": "7"}) == "2003-07"


class TestPeriodExpansion:
    def test_quarterly_range_crosses_the_year_boundary(self):
        urls = period_urls("f/{y}Q{q}.zip", "2024Q3", "2025Q2")
        assert [p for p, _ in urls] == ["2024Q3", "2024Q4", "2025Q1", "2025Q2"]

    def test_monthly_range_zero_pads_on_demand(self):
        urls = dict(period_urls("f/{y}-{mm}.zip", "2024-11", "2025-01"))
        assert urls["2024-11"].endswith("2024-11.zip")
        assert urls["2025-01"].endswith("2025-01.zip")

    def test_month_name_placeholders(self):
        """Publishers name files by month more often than numerically.

        The US CPS is `jan24pub.zip` — 73 downloadable monthly files that were
        unreachable purely because the template had no `{mon}`.
        """
        urls = dict(period_urls("f/{mon}{yy}pub.zip", "2024-01", "2024-12"))
        assert urls["2024-01"] == "f/jan24pub.zip"
        assert urls["2024-12"] == "f/dec24pub.zip"

    def test_month_name_capitalisation_variants(self):
        (_, lower), = period_urls("f/{mon}.zip", "2024-03", "2024-03")
        (_, title), = period_urls("f/{Mon}.zip", "2024-03", "2024-03")
        (_, upper), = period_urls("f/{MON}.zip", "2024-03", "2024-03")
        assert (lower, title, upper) == ("f/mar.zip", "f/Mar.zip", "f/MAR.zip")

    def test_month_names_are_rejected_on_a_quarterly_range(self):
        with pytest.raises(ValueError, match="cannot fill"):
            period_urls("f/{mon}{yy}.zip", "2024Q1", "2024Q4")

    def test_two_digit_year_placeholder(self):
        (_, url), = period_urls("f/t{q}{yy}.zip", "2003Q3", "2003Q3")
        assert url == "f/t303.zip"

    def test_template_without_a_placeholder_is_rejected(self):
        # Silently expanding to the same URL N times would report one file as N periods.
        with pytest.raises(ValueError, match="no period placeholder"):
            period_urls("f/fixed.zip", "2024Q1", "2024Q2")

    def test_placeholder_the_range_cannot_fill_is_rejected(self):
        with pytest.raises(ValueError, match="cannot fill"):
            period_urls("f/{y}-{mm}.zip", "2024Q1", "2024Q4")

    def test_mismatched_range_ends_are_rejected(self):
        with pytest.raises(ValueError, match="matching pair"):
            period_urls("f/{y}Q{q}.zip", "2024Q1", "2025-03")


class TestSoftFourOhFour:
    """The failure that makes status codes unusable as evidence."""

    def test_archive_magic_counts_as_published(self, responses):
        responses["http://h/a.zip"] = (200, "application/x-zip-compressed", ZIP)
        assert probe_url("http://h/a.zip").exists is True

    def test_html_body_under_a_200_is_not_a_file(self, responses):
        responses["http://h/missing.zip"] = (200, "text/html", SOFT_404)
        result = probe_url("http://h/missing.zip")
        assert result.exists is False
        assert "soft 404" in result.reason

    def test_unrecognised_content_is_treated_as_absent(self, responses):
        # Conservative on purpose: a false positive puts an error page into the
        # pipeline as microdata, a false negative costs one period.
        responses["http://h/odd.zip"] = (200, "application/octet-stream", b"not an archive")
        assert probe_url("http://h/odd.zip").exists is False

    def test_transport_failure_is_absent_not_an_exception(self, responses):
        responses["http://h/x.zip"] = (0, "", b"")
        assert probe_url("http://h/x.zip").exists is False


class TestDiscoverTemplate:
    def test_gaps_are_reported_not_fatal(self, responses):
        # A publisher skipping a quarter is normal; a listing would show the same gap.
        for period in ("1", "2", "4"):
            responses[f"http://h/{period}_2024.zip"] = (200, "application/zip", ZIP)
        found = discover.discover_template("http://h/{q}_{y}.zip", "2024Q1", "2024Q4")
        assert [f.period for f in found] == ["2024Q1", "2024Q2", "2024Q4"]

    def test_zero_hits_raises_rather_than_reporting_an_empty_survey(self, responses):
        # Returning [] here would read downstream as "this country published nothing",
        # which is the exact confusion the whole module exists to prevent.
        with pytest.raises(ValueError, match="matched nothing"):
            discover.discover_template("http://h/{q}_{y}.zip", "2024Q1", "2024Q4")

    def test_discovered_urls_are_the_probed_urls(self, responses):
        responses["http://h/1_2024.zip"] = (200, "application/zip", ZIP)
        found = discover.discover_template("http://h/{q}_{y}.zip", "2024Q1", "2024Q1")
        assert found[0].url == "http://h/1_2024.zip"
        assert found[0].filename == "1_2024.zip"


class TestUrlResolution:
    """A landing page links into subdirectories; a directory listing does not.

    Reducing an href to its basename and rejoining it to the index produced
    `/bases-de-datos.asp/t303_dta.zip` for INDEC's legacy index — a 404 for every
    period, discovered only at download time.
    """

    def test_page_relative_href_resolves_against_the_pages_directory(self):
        assert discover.resolve_url(
            "https://h/bases-de-datos.asp", "ftp/cuadros/eph/t303_dta.zip"
        ) == "https://h/ftp/cuadros/eph/t303_dta.zip"

    def test_directory_without_a_trailing_slash_keeps_its_last_segment(self):
        # urljoin would otherwise drop '2025' and point at the parent.
        assert discover.resolve_url(
            "https://h/Microdados/2025", "PNADC_012025.zip"
        ) == "https://h/Microdados/2025/PNADC_012025.zip"

    def test_directory_with_a_trailing_slash_is_unchanged(self):
        assert discover.resolve_url(
            "https://h/Microdados/2025/", "PNADC_012025.zip"
        ) == "https://h/Microdados/2025/PNADC_012025.zip"

    def test_absolute_href_wins(self):
        assert discover.resolve_url(
            "https://h/dir/", "https://cdn.other/abs.zip"
        ) == "https://cdn.other/abs.zip"

    def test_name_is_the_basename_but_url_keeps_the_path(self, monkeypatch):
        monkeypatch.setattr(
            discover, "fetch_text",
            lambda *a, **k: '<a href="ftp/deep/t303_dta.zip">x</a>',
        )
        found = discover.discover("https://h/index.asp", r"t(?P<q>\d)(?P<y>\d{2})_dta\.zip")
        assert found[0].filename == "t303_dta.zip"
        assert found[0].url == "https://h/ftp/deep/t303_dta.zip"
        assert found[0].period == "2003Q3"


class TestNestedDiscovery:
    """Publishers that shard a survey across per-year folders.

    Naming one year enumerates that year and reports success. Brazil's config
    listed 4 of 57 PNADC quarters that way, and nothing downstream could tell the
    difference between "4 quarters exist" and "4 quarters were looked at".
    """

    def pages(self, monkeypatch, tree: dict[str, str]):
        monkeypatch.setattr(discover, "fetch_text", lambda url, **k: tree.get(url, ""))

    def test_descends_into_matching_subdirectories(self, monkeypatch):
        self.pages(monkeypatch, {
            "https://h/root/": '<a href="2012/">2012</a><a href="2013/">2013</a>',
            "https://h/root/2012/": '<a href="S_012012.zip">a</a><a href="S_022012.zip">b</a>',
            "https://h/root/2013/": '<a href="S_012013.zip">c</a>',
        })
        found = discover.discover_nested(
            "https://h/root/", r"^\d{4}$", r"S_(?P<q>\d{2})(?P<y>\d{4})\.zip"
        )
        assert [f.period for f in found] == ["2012Q1", "2012Q2", "2013Q1"]
        assert found[0].url == "https://h/root/2012/S_012012.zip"

    def test_non_matching_siblings_are_skipped(self, monkeypatch):
        # A Documentacao/ folder next to the year folders must cost nothing.
        self.pages(monkeypatch, {
            "https://h/root/": '<a href="2012/">y</a><a href="Documentacao/">d</a>',
            "https://h/root/2012/": '<a href="S_012012.zip">a</a>',
            "https://h/root/Documentacao/": '<a href="readme.pdf">r</a>',
        })
        found = discover.discover_nested(
            "https://h/root/", r"^\d{4}$", r"S_(?P<q>\d{2})(?P<y>\d{4})\.zip"
        )
        assert [f.period for f in found] == ["2012Q1"]

    def test_an_empty_year_folder_is_not_fatal(self, monkeypatch):
        # Publishers create next year's folder before filling it.
        self.pages(monkeypatch, {
            "https://h/root/": '<a href="2012/">a</a><a href="2013/">b</a>',
            "https://h/root/2012/": '<a href="S_012012.zip">a</a>',
            "https://h/root/2013/": "",
        })
        found = discover.discover_nested(
            "https://h/root/", r"^\d{4}$", r"S_(?P<q>\d{2})(?P<y>\d{4})\.zip"
        )
        assert [f.period for f in found] == ["2012Q1"]

    def test_nothing_anywhere_raises(self, monkeypatch):
        # Returning [] would read as "this publisher released nothing".
        self.pages(monkeypatch, {
            "https://h/root/": '<a href="2012/">a</a>',
            "https://h/root/2012/": '<a href="OTHER.zip">x</a>',
        })
        with pytest.raises(ValueError, match="none contain a file matching"):
            discover.discover_nested(
                "https://h/root/", r"^\d{4}$", r"S_(?P<q>\d{2})(?P<y>\d{4})\.zip"
            )


class TestSpecCoherence:
    """Half-declared routes resolve nothing, and nothing looks like a publication lag."""

    def base(self, **overrides):
        return dict(
            name="S", measure=Measure.HOUSEHOLD_INCOME,
            date_assignment=DateAssignment.INTERVIEW_QUARTER,
            file_format="csv", value_column="v", date_column="yr,qtr",
            access_tier="open",
        ) | overrides

    def test_template_without_a_range_is_rejected(self):
        with pytest.raises(ValueError, match="period_start/period_end"):
            SurveySpec(**self.base(url_template="http://h/{y}Q{q}.zip"))

    def test_range_without_a_template_is_rejected(self):
        with pytest.raises(ValueError, match="no url_template"):
            SurveySpec(**self.base(period_start="2024Q1", period_end="2024Q4"))

    def test_index_url_without_a_pattern_is_rejected(self):
        with pytest.raises(ValueError, match="no file_pattern"):
            SurveySpec(**self.base(index_url="http://h/dir/"))

    def test_a_complete_template_route_is_accepted(self):
        spec = SurveySpec(**self.base(
            url_template="http://h/{y}Q{q}.zip", period_start="2024Q1", period_end="2024Q4",
        ))
        assert spec.index_url == ""

    def test_a_spec_with_no_route_still_constructs(self):
        # A spec also describes how to *read* records; that use has nothing to fetch.
        # Whether a route exists is Stage 2's business, and it raises there.
        assert SurveySpec(**self.base()).url_template == ""
