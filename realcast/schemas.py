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
        if self.date_assignment is DateAssignment.INTERVIEW_DAY and not self.date_column:
            raise ValueError(
                f"survey {self.name!r} claims day-level dates but names no date_column"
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


class CountryConfig(BaseModel):
    """Everything needed to build one country, both stages."""

    model_config = ConfigDict(extra="forbid")

    iso3: str = Field(min_length=3, max_length=3)
    iso2: str = Field(min_length=2, max_length=2)
    name: str
    currency: str = Field(min_length=3, max_length=3)

    # --- Channel 1: quarterly nominal GDP, local currency ------------------
    gdp_quarterly: SeriesSpec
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
        expected = {
            "gdp_quarterly": (Measure.NOMINAL_GDP, Frequency.QUARTERLY),
            "gdp_annual": (Measure.NOMINAL_GDP, Frequency.ANNUAL),
            "population": (Measure.POPULATION, Frequency.ANNUAL),
            "cpi": (Measure.CPI, Frequency.MONTHLY),
        }
        for field, (measure, freq) in expected.items():
            spec: SeriesSpec = getattr(self, field)
            if spec.measure is not measure:
                raise ValueError(f"{field} must have measure={measure}, got {spec.measure}")
            if spec.frequency is not freq:
                raise ValueError(f"{field} must have frequency={freq}, got {spec.frequency}")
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
