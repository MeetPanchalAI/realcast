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

from realcast.schemas import (
    CountryConfig,
    SeriesSpec,
    SurveyRecord,
    SurveySpec,
)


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


class SurveyRecordDraft(BaseModel):
    """One survey in the catalog — usable or not.

    Fill this in for every survey you find. A survey this pipeline cannot use is
    still worth a full entry: someone has to decide whether to chase it, and they
    cannot do that from an empty list.
    """

    name: str
    acronym: str = ""
    institution: str = Field(default="", description="The agency that runs it, e.g. INDEC")

    access: Literal[
        "auto", "scrape_required", "registration", "request", "no_microdata", "unknown"
    ] = Field(
        description=(
            "How much human effort stands between us and the raw files. "
            "'auto' = a tool of yours actually fetched a real file, so a machine can "
            "download it unattended — NEVER claim this from a search result alone. "
            "'scrape_required' = public links, but per-file names must be harvested "
            "from an index page. 'registration' = account or licence click-through. "
            "'request' = email or form, applicant must identify themselves. "
            "'no_microdata' = only aggregate tables are published. "
            "'unknown' = you could not establish it — say so rather than guessing."
        )
    )
    human_action: str = Field(
        default="",
        description=(
            "REQUIRED unless access is 'auto'. The exact steps a person must take, "
            "specific enough to follow without re-researching: which page, which form, "
            "which dropdown, who to email."
        ),
    )
    evidence: str = Field(
        default="",
        description=(
            "REQUIRED when access is 'auto'. Which tool call proved a file is really "
            "fetchable — e.g. 'probe_template: 34/34 periods returned zip magic bytes' "
            "or 'inspect_archive listed 3 members'."
        ),
    )

    index_url: str = ""
    url_template: str = ""
    download_url: str = Field(default="", description="One concrete file URL you confirmed")
    source_url: str = Field(default="", description="The human-readable landing page")

    first_period: str = Field(default="", description="e.g. '2003Q3', '1996', '2016-04'")
    last_period: str = ""
    within_year: str = Field(
        default="",
        description=(
            "Which parts of each year fieldwork covers — 'continuous across all weeks', "
            "'Q3 only', 'May and October'. Say so plainly if you could not determine it."
        ),
    )
    rounds: int | None = Field(
        default=None,
        description="Distinct dated rounds/waves in total. Under 10 is flagged as sparse.",
    )
    sample_size: int | None = Field(default=None, description="Households or persons per round")

    date_granularity: Literal["day", "month", "quarter", "wave", "year", "unknown"] = Field(
        description=(
            "The finest date a RECORD carries — check the record layout, do not infer it "
            "from how often the survey runs. A quarterly survey usually dates records only "
            "to the quarter. 'wave' means a named round with no date variable at all."
        )
    )
    date_variable: str = Field(default="", description="The column(s) carrying it")
    income_variables: list[str] = Field(
        default_factory=list, description="Income/wage column names, e.g. ['ITF','IPCF','P21']"
    )

    configured: bool = Field(
        description="True only if this survey also appears in `surveys` above as a channel"
    )
    not_configured_reason: str = Field(
        default="",
        description=(
            "REQUIRED when configured is false. Why this pipeline cannot use it — too few "
            "rounds, dated only to the year, behind a login, aggregate tables only, or "
            "superseded by another survey you did configure."
        ),
    )
    notes: str = ""


class SurveyDraft(BaseModel):
    """One survey, as proposed.

    Every field `SurveySpec` accepts must exist here, or the agent cannot express it.
    Four were missing for a while and the failure was quiet in a specific way: the
    emitted YAML still *showed* them, because `to_config()` fills them from
    `SurveySpec` defaults, so a dropped `column_spec` read as `{}` and a dropped
    `income_basis` read as `unknown` — indistinguishable from an agent that did not
    look. Brazil's first run called `parse_layout` ten times against the same archive:
    it had the layout and nowhere to put it.
    """

    name: str
    measure: Literal["household_income", "nominal_wage"]
    date_assignment: Literal["interview_day", "interview_month", "interview_quarter"]

    # --- definitional metadata: what the number actually means ---------------
    # Gross vs net and household vs equivalized move a income figure by 20-30%, and
    # nothing downstream can infer which was meant, so "unknown" has to be sayable
    # explicitly rather than arrived at by omission.
    income_basis: Literal["gross", "pre_tax_post_transfer", "net", "unknown"] = "unknown"
    income_unit: Literal[
        "household", "per_capita", "equivalized", "individual", "unknown"
    ] = "unknown"
    reference_period: Literal[
        "weekly", "monthly", "quarterly", "annual", "unknown"
    ] = "unknown"

    column_spec: dict[str, tuple[int, int]] = Field(
        default_factory=dict,
        description=(
            "Fixed-width layout as name -> [start, width], 1-indexed — exactly what "
            "parse_layout returns. REQUIRED when file_format is 'fixed_width': such a "
            "file carries no header, so without this it cannot be parsed at all. Must "
            "cover value_column, weight_column, every demographic column, and every "
            "column named in date_column."
        ),
    )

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
    subdir_pattern: str = Field(
        default="",
        description=(
            "Set when the publisher shards the survey across per-year folders — IBGE serves "
            "PNADC at Microdados/<year>/PNADC_qqyyyy.zip. Point index_url at the PARENT and "
            "put a regex for the child directory name here, e.g. r'^\\d{4}$'. Without this "
            "you must name a single year, which enumerates that year alone and reports "
            "success: Brazil listed 4 of 57 quarters that way."
        ),
    )
    url_template: str = Field(
        default="",
        description=(
            "ONLY for a publisher that serves files but no directory listing anywhere. "
            "Constructed download URL with period placeholders {y} {yy} {q} {m} {mm}, "
            "e.g. 'https://host/eph/EPH_usu_{q}_Trim_{y}_txt.zip'. Must have been "
            "verified with probe_template, and requires period_start/period_end. Leave "
            "index_url empty when using this. Prefer index_url wherever one resolves."
        ),
    )
    period_start: str = Field(
        default="",
        description="First period to expand url_template over: '2016Q2', '2016-04' or '2016'",
    )
    period_end: str = Field(
        default="",
        description="Last period, same shape as period_start. Use the newest period probe_template confirmed.",
    )
    local_dir: str = ""
    file_format: Literal["csv", "fixed_width", "stata", "spss", "parquet"]
    value_column: str
    weight_column: str = ""
    date_column: str = Field(
        default="",
        description=(
            "REQUIRED for every date_assignment, not just day-level: month and quarter "
            "surveys build their date from it too. One period column ('2025Q1'), or a "
            "year/period pair ('ANO4,TRIMESTRE')."
        ),
    )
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
    survey_catalog: list[SurveyRecordDraft] = Field(
        default_factory=list,
        description=(
            "EVERY household, income or labour-force survey this country publishes — not "
            "just the one you wired in. One entry per survey, including the ones this "
            "pipeline cannot use: too few rounds, dated only to the year, behind a login, "
            "or aggregate tables only. Those entries are the point. A reader needs to know "
            "what exists and what it would take to get it, and `surveys` above can only "
            "hold what already works."
        ),
    )

    cross_checks: dict[str, SeriesDraft] = Field(
        default_factory=dict,
        description=(
            "Optional second source for a channel, keyed by the channel it verifies: one "
            "of 'gdp_quarterly', 'gdp_annual', 'population', 'cpi', 'wage_monthly'. The "
            "pipeline compares the two and FLAGS disagreement rather than blending them, "
            "so a second source costs nothing but catches a wrong vintage or a restated "
            "series. Add one wherever a second agency publishes the same concept."
        ),
    )
    cpi_base_period: str | None = Field(
        default=None,
        description=(
            "Overrides the fleet-wide CPI base year for this country. Set it when the "
            "fleet default falls outside the CPI's coverage — Argentina's IFS series "
            "starts 2016-12, so a 2015 base cannot be computed at all. Leave null to take "
            "the fleet default."
        ),
    )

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
            survey_catalog=[SurveyRecord(**r.model_dump()) for r in self.survey_catalog],
            cross_checks={k: SeriesSpec(**v.model_dump()) for k, v in self.cross_checks.items()},
            cpi_base_period=self.cpi_base_period,
        )
