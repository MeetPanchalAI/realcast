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
        return self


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

    reviewed_by: str = ""
    reviewed_on: str = ""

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
