"""The shape the research agent is allowed to return.

A deliberately flat mirror of `realcast.schemas.CountryConfig`: plain scalars,
plain lists, no dict-keyed-by-arbitrary-string, no tuples. Structured outputs
constrain the model to a JSON Schema, and the constructs the real config uses for
ergonomics (`dict[str, tuple[int, int]]` for fixed-width layouts) do not express
cleanly there.

Keeping the two apart has a second benefit that matters more: the draft is
**untrusted**. It is a research proposal, not a config. It gets validated through
`CountryConfig` — which enforces that a series claiming to be nominal GDP really
is, that a CPI is monthly, that a survey has a date — and only then written to
disk for a human to read. The agent cannot produce a config that bypasses those
checks, because it never produces a config at all.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from realcast.schemas import CountryConfig, SeriesSpec, SurveySpec


class SeriesDraft(BaseModel):
    provider: Literal["worldbank", "dbnomics", "csv", "http_csv"]
    code: str = Field(description="Provider-specific series locator, exactly as the API expects")
    measure: Literal["nominal_gdp", "population", "cpi", "nominal_wage"]
    frequency: Literal["D", "M", "Q", "A"]
    unit: Literal[
        "lcu", "lcu_thousands", "lcu_millions", "lcu_billions", "persons", "index"
    ]
    seasonally_adjusted: bool
    source_name: str = ""
    source_url: str = ""
    notes: str = Field(default="", description="What this series is and how you verified it")


class SurveyDraft(BaseModel):
    name: str
    measure: Literal["household_income", "nominal_wage"]
    date_assignment: Literal["interview_day", "interview_month", "interview_quarter"]
    index_url: str = Field(
        default="",
        description=(
            "Directory index to ENUMERATE periods from. Never a hard-coded per-year file list "
            "— a publisher that changes its naming makes a fixed list silently stale."
        ),
    )
    file_pattern: str = Field(
        default="",
        description=(
            "Regex with named groups y/m/q identifying the period. Revision suffixes must be "
            "OPTIONAL, e.g. r'SURVEY_(?P<q>\\d{2})(?P<y>\\d{4})(?:_\\d+)?\\.zip'"
        ),
    )
    local_dir: str = ""
    file_format: Literal["csv", "fixed_width", "stata", "spss", "parquet"]
    value_column: str
    weight_column: str = ""
    date_column: str = ""
    demographic_columns: list[str] = Field(
        default_factory=list,
        description="Columns to rake on, to remove sample-composition drift between windows",
    )
    avg_interview_day: int = 15
    access_tier: Literal["open", "registration", "manual"]
    source_url: str = ""
    notes: str = ""


class ConfigDraft(BaseModel):
    """A researched, not-yet-trusted country configuration."""

    iso3: str
    iso2: str
    name: str
    currency: str

    gdp_quarterly: SeriesDraft
    gdp_annual: SeriesDraft
    population: SeriesDraft
    cpi: SeriesDraft
    wage_monthly: SeriesDraft | None = Field(
        default=None,
        description=(
            "Official monthly wage series, or null if the statistics office publishes none. "
            "Null is the correct answer when none exists — do not substitute a series that "
            "is not a wage."
        ),
    )
    surveys: list[SurveyDraft] = Field(default_factory=list)

    research_notes: str = Field(
        default="", description="What you checked, what you rejected, and why"
    )
    open_questions: list[str] = Field(
        default_factory=list, description="Anything a human reviewer must verify before this ships"
    )

    def to_config(self) -> CountryConfig:
        """Validate the draft into a real config. Raises on anything inconsistent."""
        return CountryConfig(
            iso3=self.iso3.upper(),
            iso2=self.iso2.upper(),
            name=self.name,
            currency=self.currency.upper(),
            gdp_quarterly=SeriesSpec(**self.gdp_quarterly.model_dump()),
            gdp_annual=SeriesSpec(**self.gdp_annual.model_dump()),
            population=SeriesSpec(**self.population.model_dump()),
            cpi=SeriesSpec(**self.cpi.model_dump()),
            wage_monthly=(
                SeriesSpec(**self.wage_monthly.model_dump()) if self.wage_monthly else None
            ),
            surveys=[SurveySpec(**s.model_dump()) for s in self.surveys],
        )
