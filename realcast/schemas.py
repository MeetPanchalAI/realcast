"""Typed country configuration.

A config is drafted by the research agent, reviewed by a human, and committed to
`configs/countries/<iso3>.yaml`. The scheduled build only ever reads committed
configs — it never calls an LLM, so a scheduled run cannot invent a source.

Validation here is deliberately strict. A config that would silently produce a
wrong series (nominal GDP labelled real, a survey with no date, a CPI in the
wrong base) must fail at load time rather than at interpretation time.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Frequency(StrEnum):
    DAILY = "D"
    MONTHLY = "M"
    QUARTERLY = "Q"
    ANNUAL = "A"


class Measure(StrEnum):
    """What a series actually measures. Never inferred from its name."""

    NOMINAL_GDP = "nominal_gdp"
    POPULATION = "population"
    CPI = "cpi"
    NOMINAL_WAGE = "nominal_wage"
    HOUSEHOLD_INCOME = "household_income"


class Unit(StrEnum):
    LCU = "lcu"
    LCU_THOUSANDS = "lcu_thousands"
    LCU_MILLIONS = "lcu_millions"
    LCU_BILLIONS = "lcu_billions"
    PERSONS = "persons"
    INDEX = "index"

    @property
    def lcu_scale(self) -> float:
        """Multiplier that converts this unit to units of local currency."""
        return {
            Unit.LCU: 1.0,
            Unit.LCU_THOUSANDS: 1e3,
            Unit.LCU_MILLIONS: 1e6,
            Unit.LCU_BILLIONS: 1e9,
        }.get(self, 1.0)


class SeriesSpec(BaseModel):
    """One fetchable time series."""

    model_config = ConfigDict(extra="forbid")

    provider: Literal["worldbank", "dbnomics", "csv", "http_csv"]
    code: str = Field(min_length=1, description="Provider-specific series locator")
    measure: Measure
    frequency: Frequency
    unit: Unit
    seasonally_adjusted: bool = False
    # Free-text provenance a human can check the code against.
    source_name: str = ""
    source_url: str = ""
    notes: str = ""

    @model_validator(mode="after")
    def _unit_matches_measure(self) -> SeriesSpec:
        if self.measure is Measure.CPI and self.unit is not Unit.INDEX:
            raise ValueError("a CPI series must have unit=index")
        if self.measure is Measure.POPULATION and self.unit is not Unit.PERSONS:
            raise ValueError("a population series must have unit=persons")
        if self.measure in (Measure.NOMINAL_GDP, Measure.NOMINAL_WAGE) and not self.unit.lcu_scale:
            raise ValueError(f"{self.measure} must be denominated in local currency, got {self.unit}")
        return self


class DateAssignment(StrEnum):
    """How a survey record gets the observation date its income is deflated at.

    This is the single most consequential survey setting. A record deflated at
    the wrong date is deflated by the wrong CPI, and the error is invisible.
    """

    INTERVIEW_DAY = "interview_day"      # a real per-record date → daily series
    INTERVIEW_MONTH = "interview_month"  # month known → mid-month stand-in
    INTERVIEW_QUARTER = "interview_quarter"  # quarter only → mid-quarter, coarse


class IncomeBasis(StrEnum):
    """Whose income, before or after what.

    Two surveys both truthfully reporting "household income" can differ by 30% on
    these axes alone. Recording the basis is what makes a number comparable to
    anything else; a figure without it is not wrong so much as uninterpretable.
    """

    GROSS = "gross"                    # before tax and before transfers
    PRE_TAX_POST_TRANSFER = "pre_tax_post_transfer"
    NET = "net"                        # after tax and transfers ("disposable")
    UNKNOWN = "unknown"


class IncomeUnit(StrEnum):
    """The unit income is expressed per."""

    HOUSEHOLD = "household"            # raw household total
    PER_CAPITA = "per_capita"          # household total / members
    EQUIVALIZED = "equivalized"        # OECD-style equivalence scale applied
    INDIVIDUAL = "individual"          # one earner's own income
    UNKNOWN = "unknown"


class ReferencePeriod(StrEnum):
    """The span the income question asks about.

    Distinct from the interview date. A survey asking "income last year" and dated
    to the interview day attaches a value to a date twelve months after the income
    was earned; treating that as a same-day observation shifts the series by a year
    and inflates it by whatever inflation ran in between.
    """

    WEEKLY = "weekly"
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    ANNUAL = "annual"
    UNKNOWN = "unknown"


class SurveySpec(BaseModel):
    """A household survey with a dated income or wage measure.

    A survey whose finest temporal resolution is the year is rejected at load
    time: it cannot seed a sub-annual target, and accepting one would silently
    flatten the very variation the nowcast exists to capture.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    measure: Measure
    date_assignment: DateAssignment

    # --- definitional metadata: what the number actually means ---------------
    income_basis: IncomeBasis = IncomeBasis.UNKNOWN
    income_unit: IncomeUnit = IncomeUnit.UNKNOWN
    reference_period: ReferencePeriod = ReferencePeriod.UNKNOWN
    # Where the periods live. `index_url` is enumerated at run time rather than
    # a hard-coded file list, so new releases are picked up without a code edit.
    index_url: str = ""
    file_pattern: str = ""
    # Set when a publisher shards the survey across per-year folders, as IBGE does
    # (`Microdados/<year>/PNADC_qqyyyy.zip`). Without it a config has to name one
    # year, which enumerates that year and reports success — Brazil listed 4 of 57
    # quarters that way. Matches the CHILD DIRECTORY name, e.g. r"^\d{4}$".
    subdir_pattern: str = ""
    # The fallback for publishers that serve files but no index at all. INDEC is
    # the case that forced it: every EPH quarter sits at a regular URL and no
    # directory listing exists anywhere on the site, so enumeration cannot reach
    # a survey that is completely open. Each constructed URL is probed and kept
    # only if the bytes prove it is a file, so this is still evidence rather than
    # assumption — see `realcast.sources.discover.discover_template`.
    #
    # Prefer `index_url` when the publisher has one: a listing surfaces periods
    # and renamings nobody predicted, and a template by construction cannot.
    url_template: str = ""
    period_start: str = ""
    period_end: str = ""
    local_dir: str = ""
    file_format: Literal["csv", "fixed_width", "stata", "spss", "parquet"] = "csv"

    value_column: str = ""
    weight_column: str = ""
    date_column: str = ""
    # Columns raked to national margins to remove "who got surveyed" drift.
    demographic_columns: list[str] = Field(default_factory=list)
    # Fixed-width layouts need explicit (start, width) per column.
    column_spec: dict[str, tuple[int, int]] = Field(default_factory=dict)

    # For month-resolution surveys: the expected interview day within the month.
    # 15 is the honest default (fieldwork spans the month); a country that knows
    # its fieldwork concentrates earlier or later should override it.
    avg_interview_day: Annotated[int, Field(ge=1, le=28)] = 15

    access_tier: Literal["open", "registration", "manual"] = "open"
    source_url: str = ""
    notes: str = ""

    @field_validator("demographic_columns")
    @classmethod
    def _dedupe(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(v))

    @model_validator(mode="after")
    def _needs_a_date(self) -> SurveySpec:
        # Every assignment needs a column to date from — day-level reads it directly,
        # month and quarter build a mid-period stamp out of it. Only day-level was
        # checked before, so a quarter survey could validate with no date_column at
        # all and then fail deep inside Stage 2 with a bare KeyError. Argentina's
        # first working EPH draft did exactly that.
        if not self.date_column:
            raise ValueError(
                f"survey {self.name!r} is dated {self.date_assignment} but names no "
                "date_column. Set it to one period column ('2025Q1') or a pair "
                "('ANO4,TRIMESTRE')."
            )
        if self.measure not in (Measure.HOUSEHOLD_INCOME, Measure.NOMINAL_WAGE):
            raise ValueError(
                f"survey {self.name!r} measures {self.measure}; Stage 2 needs income or wages"
            )
        # A day-dated survey whose income question covers the previous *year* is
        # not a daily observation of anything. Attaching it to the interview date
        # misdates the income by up to twelve months and misdeflates it by
        # whatever inflation ran over that span.
        if (
            self.date_assignment is DateAssignment.INTERVIEW_DAY
            and self.reference_period is ReferencePeriod.ANNUAL
        ):
            raise ValueError(
                f"survey {self.name!r} is dated to the interview day but its income "
                "question covers a full year. Those are incompatible: the value would be "
                "dated up to twelve months after the income was earned. Either use a "
                "sub-annual reference period or drop the survey."
            )
        return self

    @model_validator(mode="after")
    def _route_is_coherent(self) -> SurveySpec:
        """A declared route must be declared completely.

        These are internal-consistency checks only — whether a spec names *any*
        route is Stage 2's business, because a spec is also a description of how
        to read records and that use has nothing to fetch. What is caught here is
        the half-specified route: `url_template` without a range expands to
        nothing, and Stage 2 would surface that as a survey with no periods,
        which is indistinguishable from a publication lag.
        """
        if self.url_template and not (self.period_start and self.period_end):
            raise ValueError(
                f"survey {self.name!r} sets url_template but not period_start/period_end. "
                "A template needs a range to expand over; without one it enumerates nothing."
            )
        if (self.period_start or self.period_end) and not self.url_template:
            raise ValueError(
                f"survey {self.name!r} sets a period range but no url_template to expand it."
            )
        if self.index_url and not self.file_pattern:
            raise ValueError(
                f"survey {self.name!r} sets index_url but no file_pattern to match against it."
            )
        return self

    @property
    def definition(self) -> dict[str, str]:
        """The definitional fingerprint, carried through to the output.

        `statistic` is what *this pipeline* computes, not what the source reports:
        a weighted geometric mean, which is the median-like central tendency for
        right-skewed income. Recording it matters because "household income" alone
        does not distinguish a mean from a median, and the two diverge by 20-30% in
        most income distributions.
        """
        return {
            "measure": str(self.measure),
            "statistic": "weighted_geometric_mean",
            "income_basis": str(self.income_basis),
            "income_unit": str(self.income_unit),
            "reference_period": str(self.reference_period),
            "date_assignment": str(self.date_assignment),
        }


class SurveyAccess(StrEnum):
    """How much human effort standing between us and the raw microdata.

    The distinction that matters operationally is the first value against all the
    others: `AUTO` means a machine can fetch it tonight, everything else means a
    person has to do something first. `needs_human` collapses it back to that
    boolean; the finer grades exist because the *action* differs — a licence
    click-through is five minutes, a survey with no microdata at all is a dead end.
    """

    AUTO = "auto"                    # a tool fetched a real file — no human needed
    SCRAPE_REQUIRED = "scrape_required"  # public, but per-file links must be harvested
    REGISTRATION = "registration"    # account or licence click-through first
    REQUEST = "request"              # email/form, applicant must identify themselves
    NO_MICRODATA = "no_microdata"    # only aggregate tables are published
    UNKNOWN = "unknown"              # not established — never assume AUTO


class DateGranularity(StrEnum):
    """The finest date a record carries. Coarser than `DateAssignment` allows.

    `DateAssignment` only has the three values Stage 2 can consume. A catalog has
    to describe surveys the pipeline cannot use, and "dated only to the year" or
    "dated to a wave" is exactly the finding worth recording — so this enum goes
    further down.
    """

    DAY = "day"
    MONTH = "month"
    QUARTER = "quarter"
    WAVE = "wave"        # a named round with no date variable
    YEAR = "year"
    UNKNOWN = "unknown"


# Below this many distinct dated rounds, a survey cannot carry a high-frequency
# series on its own, however good it is otherwise.
SPARSE_BELOW_ROUNDS = 10


class SurveyRecord(BaseModel):
    """One survey a country publishes — whether or not this pipeline can use it.

    Deliberately permissive where `SurveySpec` is strict. A `SurveySpec` describes
    a *working channel*: it demands a value column, a weight, a date finer than
    the year, and a route to the files, because Stage 2 cannot run without them.
    That strictness means a survey which fails any of those tests cannot be
    written down at all — and so, for a long time, was not. Every `surveys: []` in
    this repo recorded that silence rather than an absence.

    A record answers a different question: what exists, how to get it, and why it
    is or is not wired in. It is documentation with evidence attached, not
    configuration — nothing here is read by the build.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    acronym: str = ""
    institution: str = ""

    # --- getting the data -------------------------------------------------
    access: SurveyAccess = SurveyAccess.UNKNOWN
    # Required whenever a human is in the loop. "Registration required" without the
    # steps is a dead end that has to be re-researched by whoever picks it up.
    human_action: str = ""
    # What actually proved the access grade — a probed URL, a listing, a fetched
    # archive. An unevidenced AUTO is the one claim that costs a wasted download run.
    evidence: str = ""

    index_url: str = ""
    url_template: str = ""
    download_url: str = ""
    source_url: str = ""

    # --- what it covers ---------------------------------------------------
    first_period: str = ""
    last_period: str = ""
    within_year: str = ""       # "continuous across all weeks", "Q3 only", "May + October"
    rounds: int | None = None   # distinct dated rounds, for the sparsity test
    sample_size: int | None = None

    # --- what it measures -------------------------------------------------
    date_granularity: DateGranularity = DateGranularity.UNKNOWN
    date_variable: str = ""
    income_variables: list[str] = Field(default_factory=list)

    # --- why it is, or is not, a channel ----------------------------------
    configured: bool = False
    not_configured_reason: str = ""
    notes: str = ""

    @property
    def needs_human(self) -> bool:
        """True when a person must act before a machine can fetch this."""
        return self.access is not SurveyAccess.AUTO

    @property
    def is_sparse(self) -> bool:
        """Too few dated rounds to carry a high-frequency series alone."""
        return self.rounds is not None and self.rounds < SPARSE_BELOW_ROUNDS

    @property
    def flags(self) -> list[str]:
        """Everything a reviewer should see at a glance."""
        out: list[str] = []
        if self.needs_human:
            out.append(f"HUMAN: {self.access}")
        if self.is_sparse:
            out.append(f"SPARSE ({self.rounds} rounds)")
        if self.date_granularity in (DateGranularity.YEAR, DateGranularity.UNKNOWN):
            out.append(f"DATE: {self.date_granularity}")
        return out

    @model_validator(mode="after")
    def _human_access_names_the_action(self) -> SurveyRecord:
        if self.needs_human and self.access is not SurveyAccess.UNKNOWN:
            if not self.human_action.strip():
                raise ValueError(
                    f"survey {self.name!r} is access={self.access} but names no "
                    "human_action. Record the exact steps — a bare 'registration "
                    "required' has to be researched again by whoever picks it up."
                )
        if self.access is SurveyAccess.AUTO and not self.evidence.strip():
            raise ValueError(
                f"survey {self.name!r} claims access=auto but cites no evidence. "
                "Name the tool result that proved a file is fetchable; an unverified "
                "'auto' sends a download run at a URL nobody has tried."
            )
        if not self.configured and not self.not_configured_reason.strip():
            raise ValueError(
                f"survey {self.name!r} is not configured as a channel but gives no "
                "reason. An unexplained omission is the failure this catalog exists "
                "to end."
            )
        return self


class CountryConfig(BaseModel):
    """Everything needed to build one country, both stages."""

    model_config = ConfigDict(extra="forbid")

    iso3: str = Field(min_length=3, max_length=3)
    iso2: str = Field(min_length=2, max_length=2)
    name: str
    currency: str = Field(min_length=3, max_length=3)

    # --- Channel 1: quarterly nominal GDP, local currency ------------------
    # Optional, because it genuinely does not exist everywhere. The UAE publishes
    # annual national accounts only. Such a country still builds: the annual anchor
    # carries level and trend, and Boot–Feibes–Lisman produces a smooth sub-annual
    # path from the benchmarks alone. What is lost is the within-year *shape*, which
    # no source supplies — so it is recorded as absent rather than fabricated.
    gdp_quarterly: SeriesSpec | None = None
    # --- Channel 2: the annual anchor (level and trend) --------------------
    gdp_annual: SeriesSpec
    population: SeriesSpec
    cpi: SeriesSpec
    # --- Channel 4: official monthly wages, where published ---------------
    # Absent in many countries. `None` says so, rather than substituting
    # something that is not a wage.
    wage_monthly: SeriesSpec | None = None
    # --- Channel 3: household surveys -------------------------------------
    surveys: list[SurveySpec] = Field(default_factory=list)

    # Every survey the country publishes, including the ones no channel can use.
    # `surveys` above is the subset that is wired in; this is the record of what
    # was found, how to get it, and — for anything not wired in — why not.
    #
    # These are separate lists rather than one because they answer to different
    # standards. A SurveySpec must satisfy the pipeline or the build breaks; a
    # SurveyRecord must satisfy a reader. Collapsing them would either loosen the
    # spec until bad configs load, or tighten the catalog until the un-usable
    # surveys — the ones a human most needs to know about — cannot be written down.
    survey_catalog: list[SurveyRecord] = Field(default_factory=list)

    # --- Cross-check sources ----------------------------------------------
    # A SECOND, independent source for a channel already configured above. It is
    # never blended into the result: it is fetched, put through the *same* CPI at
    # the *same* base, compared, and any divergence is reported. The primary
    # always wins.
    #
    # Blending is what this deliberately does not do. Two GDP series that disagree
    # usually disagree because they are different vintages, different vintage
    # bases, or different concepts — averaging them produces a number that matches
    # neither source and cannot be reconciled with either agency's published
    # figure. Flagging the gap keeps it a question a human answers.
    cross_checks: dict[str, SeriesSpec] = Field(
        default_factory=dict,
        description="channel name -> a second source for it, e.g. {'gdp_annual': {...}}",
    )

    # Overrides the fleet-wide CPI base for this country. Needed where the fleet
    # default is outside the CPI's coverage: Argentina's IFS series begins 2016-12,
    # so a 2015 base cannot be computed at all. Set explicitly rather than silently
    # falling back, so the panel records which base each country is on.
    cpi_base_period: str | None = None

    reviewed_by: str = ""
    reviewed_on: str = ""

    @field_validator("cross_checks")
    @classmethod
    def _known_channels(cls, v: dict[str, SeriesSpec]) -> dict[str, SeriesSpec]:
        allowed = {"gdp_quarterly", "gdp_annual", "population", "cpi", "wage_monthly"}
        unknown = set(v) - allowed
        if unknown:
            raise ValueError(
                f"cross_checks names unknown channel(s) {sorted(unknown)}; "
                f"expected any of {sorted(allowed)}"
            )
        return v

    @model_validator(mode="after")
    def _measures_are_what_they_claim(self) -> CountryConfig:
        expected: dict[str, tuple[Measure, tuple[Frequency, ...]]] = {
            "gdp_quarterly": (Measure.NOMINAL_GDP, (Frequency.QUARTERLY,)),
            "gdp_annual": (Measure.NOMINAL_GDP, (Frequency.ANNUAL,)),
            "population": (Measure.POPULATION, (Frequency.ANNUAL,)),
            # Monthly is strongly preferred, but quarterly is accepted because some
            # agencies publish nothing finer: Australia's ABS CPI is quarterly, and
            # IFS carries no monthly series for it at all. A quarterly CPI is
            # interpolated to monthly and the approximation is recorded — refusing
            # the country outright would be a worse answer than a stated limitation.
            "cpi": (Measure.CPI, (Frequency.MONTHLY, Frequency.QUARTERLY)),
        }
        for field, (measure, frequencies) in expected.items():
            spec: SeriesSpec | None = getattr(self, field)
            if spec is None:
                continue
            if spec.measure is not measure:
                raise ValueError(f"{field} must have measure={measure}, got {spec.measure}")
            if spec.frequency not in frequencies:
                allowed = " or ".join(str(f) for f in frequencies)
                raise ValueError(
                    f"{field} must have frequency={allowed}, got {spec.frequency}"
                )
        if self.wage_monthly is not None:
            if self.wage_monthly.measure is not Measure.NOMINAL_WAGE:
                raise ValueError("wage_monthly must have measure=nominal_wage")
            if self.wage_monthly.frequency is not Frequency.MONTHLY:
                raise ValueError("wage_monthly must have frequency=M")
        return self

    @classmethod
    def load(cls, path: Path) -> CountryConfig:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"{path} does not contain a YAML mapping")
        return cls.model_validate(raw)

    def dump(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = self.model_dump(mode="json", exclude_none=True)
        path.write_text(
            yaml.safe_dump(payload, sort_keys=False, allow_unicode=True, width=100),
            encoding="utf-8",
        )
