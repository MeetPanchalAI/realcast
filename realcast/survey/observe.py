"""Assigning an observation date to every survey record.

This is the step that decides which CPI deflates each record, so getting it wrong
is a systematic error, not noise. The ladder — always take the finest resolution
the survey actually publishes:

=========================================  ==================================  ===========
Survey gives you                           Assigned date                       Series
=========================================  ==================================  ===========
day of interview                           the real date                       daily
month of interview                         mid-month (configurable)            monthly
quarter of interview                       mid-quarter, day 15                 quarterly
year only, or no date                      — **rejected**                      —
=========================================  ==================================  ===========

For a month-resolution survey, mid-month is the *expected value* of an unknown
interview date: fieldwork ran across the month, so the 15th is the honest stand-in
rather than a guess dressed up as precision. A country that knows its fieldwork
concentrates early or late overrides `avg_interview_day`.

A year-only survey is rejected rather than spread across the year. Assigning
twelve identical monthly values would create a flat line the bridge would happily
fit, reporting confident within-year structure that the survey never measured.
"""

from __future__ import annotations

import pandas as pd

from realcast.schemas import DateAssignment, SurveySpec


class UndatedSurvey(ValueError):
    """The survey has no temporal dimension finer than a year."""


def assign_dates(frame: pd.DataFrame, spec: SurveySpec) -> pd.Series:
    """Return the observation date for every record in `frame`."""
    if spec.date_assignment is DateAssignment.INTERVIEW_DAY:
        return _from_day(frame, spec)
    if spec.date_assignment is DateAssignment.INTERVIEW_MONTH:
        return _from_month(frame, spec)
    if spec.date_assignment is DateAssignment.INTERVIEW_QUARTER:
        return _from_quarter(frame, spec)
    raise UndatedSurvey(  # pragma: no cover - enum is exhaustive
        f"survey {spec.name!r} has no usable date assignment"
    )


def _require(frame: pd.DataFrame, column: str, spec: SurveySpec) -> pd.Series:
    if column not in frame.columns:
        raise KeyError(
            f"survey {spec.name!r} needs column {column!r} to date its records, but the "
            f"parsed file has: {', '.join(map(str, frame.columns[:20]))}"
        )
    return frame[column]


def _from_day(frame: pd.DataFrame, spec: SurveySpec) -> pd.Series:
    raw = _require(frame, spec.date_column, spec)
    dates = pd.to_datetime(raw, errors="coerce")
    if dates.isna().all():
        raise UndatedSurvey(
            f"survey {spec.name!r} declares day-level dates but column "
            f"{spec.date_column!r} parsed to no valid dates at all"
        )
    return dates.dt.normalize().rename("observed_on")


def _from_month(frame: pd.DataFrame, spec: SurveySpec) -> pd.Series:
    """Build mid-month dates from a year/month pair, or from a period column."""
    year, month = _year_month_columns(frame, spec)
    day = spec.avg_interview_day
    stamps = pd.to_datetime(
        pd.DataFrame({"year": year, "month": month, "day": day}), errors="coerce"
    )
    if stamps.isna().all():
        raise UndatedSurvey(f"survey {spec.name!r}: could not build any month-level date")
    return stamps.dt.normalize().rename("observed_on")


def _from_quarter(frame: pd.DataFrame, spec: SurveySpec) -> pd.Series:
    year, quarter = _year_month_columns(frame, spec, quarter=True)
    # Mid-quarter: the second of its three months.
    month = (pd.to_numeric(quarter, errors="coerce") - 1) * 3 + 2
    stamps = pd.to_datetime(
        pd.DataFrame({"year": year, "month": month, "day": 15}), errors="coerce"
    )
    if stamps.isna().all():
        raise UndatedSurvey(f"survey {spec.name!r}: could not build any quarter-level date")
    return stamps.dt.normalize().rename("observed_on")


def _year_month_columns(
    frame: pd.DataFrame, spec: SurveySpec, *, quarter: bool = False
) -> tuple[pd.Series, pd.Series]:
    """Resolve year and month/quarter, from either two columns or one period column.

    `date_column` may name a single period column ("2025-03", "2025Q1") or a
    comma-separated pair of columns ("HRYEAR4,HRMONTH").
    """
    spec_cols = [c.strip() for c in spec.date_column.split(",") if c.strip()]
    if len(spec_cols) == 2:
        return _require(frame, spec_cols[0], spec), _require(frame, spec_cols[1], spec)

    if len(spec_cols) == 1:
        raw = _require(frame, spec_cols[0], spec).astype(str)
        periods = pd.PeriodIndex(
            pd.to_datetime(raw, errors="coerce"), freq="Q" if quarter else "M"
        )
        years = pd.Series(periods.year, index=frame.index)
        sub = pd.Series(periods.quarter if quarter else periods.month, index=frame.index)
        return years, sub

    raise KeyError(
        f"survey {spec.name!r} must set date_column to either one period column or "
        f"'year_col,month_col'; got {spec.date_column!r}"
    )


def implied_frequency(spec: SurveySpec) -> str:
    """The finest frequency this survey can honestly support."""
    return {
        DateAssignment.INTERVIEW_DAY: "D",
        DateAssignment.INTERVIEW_MONTH: "M",
        DateAssignment.INTERVIEW_QUARTER: "Q",
    }[spec.date_assignment]
