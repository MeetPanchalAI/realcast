"""Variable-window aggregation of survey records into a series.

A single day of fieldwork is far too thin to read directly, so each observation
is a **trailing window** of the last few days. The window is *variable*: it starts
narrow and widens only until the window carries enough effective sample to be
worth reporting. That trade is explicit rather than fixed — a wide window is
smooth but stale, a narrow one is current but noisy, and which one you can afford
depends on how much fieldwork happened to land in that stretch.

Two choices worth stating:

* **Trailing only, never centred.** The window ends at the observation date and
  looks backwards. A centred window would use future fieldwork to date today's
  estimate — fine for describing history, fatal for a nowcast, and invisible in
  backtests unless you look for it.
* **Aggregated in logs.** Income is right-skewed with a long top tail, so a
  plain weighted mean of a thin window swings on whether one wealthy household
  was sampled. The geometric mean (weighted mean of logs) plus optional tail
  trimming tracks the typical household instead of the tail.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from realcast.survey.rake import (
    RakeResult,
    effective_sample_size,
    rake,
    reference_margins,
)


@dataclass(frozen=True)
class WindowPoint:
    """One aggregated observation, with everything needed to judge it."""

    date: pd.Timestamp
    value: float
    records: int
    effective_n: float
    window_days: int
    raked_dimensions: int
    rake_converged: bool


def aggregate(
    records: pd.DataFrame,
    *,
    value_column: str = "real_value",
    date_column: str = "observed_on",
    weight_column: str = "weight",
    demographic_columns: list[str] | None = None,
    min_window_days: int = 7,
    max_window_days: int = 90,
    min_effective_n: float = 30.0,
    trim_quantile: float = 0.01,
    frequency: str = "D",
) -> tuple[pd.Series, pd.DataFrame]:
    """Aggregate dated records into a series, controlling for composition.

    Returns ``(series, diagnostics)``. The diagnostics frame carries per-point
    sample size, effective sample size, and the window width that was needed —
    the numbers that say whether a given point should be believed.
    """
    demographic_columns = demographic_columns or []
    frame = records.dropna(subset=[value_column, date_column]).copy()
    if frame.empty:
        return pd.Series(dtype=float, name="survey"), pd.DataFrame()

    frame[date_column] = pd.to_datetime(frame[date_column]).dt.normalize()
    # Sorting once lets each window be sliced by binary search instead of masking
    # the whole frame per anchor — the difference between seconds and minutes on a
    # daily survey with years of fieldwork.
    frame = frame.sort_values(date_column, kind="stable").reset_index(drop=True)
    if weight_column not in frame.columns:
        frame[weight_column] = 1.0
    frame[weight_column] = pd.to_numeric(frame[weight_column], errors="coerce").fillna(0.0)
    frame = frame[frame[weight_column] > 0]
    # Income is aggregated in logs, so non-positive values have no place in the
    # geometric mean. Zero-income records are a real category, but they belong in
    # a participation measure, not an income level.
    frame = frame[pd.to_numeric(frame[value_column], errors="coerce") > 0]
    if frame.empty:
        return pd.Series(dtype=float, name="survey"), pd.DataFrame()

    # The reference composition is the whole pooled survey, computed once.
    margins = reference_margins(frame, demographic_columns, frame[weight_column])

    anchors = _anchor_dates(frame[date_column], frequency)
    ordered_dates = frame[date_column].to_numpy()
    points: list[WindowPoint] = []

    for anchor in anchors:
        point = _one_window(
            frame,
            ordered_dates,
            anchor=anchor,
            margins=margins,
            value_column=value_column,
            weight_column=weight_column,
            min_window_days=min_window_days,
            max_window_days=max_window_days,
            min_effective_n=min_effective_n,
            trim_quantile=trim_quantile,
        )
        if point is not None:
            points.append(point)

    if not points:
        return pd.Series(dtype=float, name="survey"), pd.DataFrame()

    diagnostics = pd.DataFrame([p.__dict__ for p in points]).set_index("date")
    series = diagnostics["value"].rename("survey")
    return series, diagnostics


def _anchor_dates(dates: pd.Series, frequency: str) -> pd.DatetimeIndex:
    """The dates the series is reported on."""
    lo, hi = dates.min().normalize(), dates.max().normalize()
    if frequency == "D":
        return pd.date_range(lo, hi, freq="D")
    # For coarser output, report at each period's end so the window is complete.
    return pd.period_range(lo, hi, freq=frequency).to_timestamp(how="end").normalize()


def _one_window(
    frame: pd.DataFrame,
    ordered_dates,
    *,
    anchor: pd.Timestamp,
    margins: dict[str, pd.Series],
    value_column: str,
    weight_column: str,
    min_window_days: int,
    max_window_days: int,
    min_effective_n: float,
    trim_quantile: float,
) -> WindowPoint | None:
    """Widen a trailing window until it is both thick enough and *correctable*.

    Two conditions, and the second is the one that is easy to miss. A window needs
    enough effective sample, **and** it needs to be rakeable onto the reference
    composition. Those come apart exactly when it matters: if a field crew works
    one region for a month, a one-week window is plentifully large and contains a
    single region, so raking has nothing to trade against and silently does
    nothing. The composition artefact then survives into the series looking like
    an income swing.

    So the window widens until the raking converges. If it never does, the point
    is still emitted — dropping it would lose real coverage — but flagged, and
    `sparsity_report` surfaces the share of windows affected.
    """
    width = min_window_days
    best: tuple[pd.DataFrame, RakeResult, float, int] | None = None

    while width <= max_window_days:
        start = anchor - pd.Timedelta(days=width - 1)
        lo = int(np.searchsorted(ordered_dates, np.datetime64(start), side="left"))
        hi = int(np.searchsorted(ordered_dates, np.datetime64(anchor), side="right"))
        window = frame.iloc[lo:hi]

        if not window.empty:
            ess = effective_sample_size(window[weight_column])
            if ess >= min_effective_n:
                raked = rake(window, window[weight_column], margins)
                best = (window, raked, ess, width)
                if raked.converged:
                    break
        width *= 2

    if best is None:
        # Even the widest window is too thin. Emitting the point anyway would put
        # a number carrying no information next to numbers that carry some.
        return None

    window, raked, ess, width = best
    values = pd.to_numeric(window[value_column], errors="coerce")
    weights = raked.weights

    if 0 < trim_quantile < 0.5 and len(values) >= 20:
        lo, hi = values.quantile([trim_quantile, 1 - trim_quantile])
        keep = (values >= lo) & (values <= hi)
        values, weights = values[keep], weights[keep]

    if weights.sum() <= 0 or values.empty:
        return None

    geometric_mean = float(np.exp(np.average(np.log(values.to_numpy()), weights=weights.to_numpy())))

    return WindowPoint(
        date=anchor,
        value=geometric_mean,
        records=int(len(window)),
        effective_n=float(ess),
        window_days=int(width),
        raked_dimensions=len(raked.dimensions),
        rake_converged=bool(raked.converged),
    )


def sparsity_report(diagnostics: pd.DataFrame) -> dict[str, float]:
    """Summarise how thin the series is — reported alongside every build."""
    if diagnostics.empty:
        return {"points": 0}
    return {
        "points": int(len(diagnostics)),
        "median_records": float(diagnostics["records"].median()),
        "median_effective_n": float(diagnostics["effective_n"].median()),
        "median_window_days": float(diagnostics["window_days"].median()),
        "widest_window_days": float(diagnostics["window_days"].max()),
        "share_rake_converged": float(diagnostics["rake_converged"].mean()),
    }
