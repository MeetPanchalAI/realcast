"""Population interpolation and per-capita conversion.

Population is published annually; every other channel is quarterly or finer. The
interpolation is **log-linear**, because population compounds. Linear
interpolation of a geometrically growing series sits below the true path for the
whole interior of each year — a small bias, but a consistently signed one, which
is worse than noise in a level series.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def _midpoint(period: pd.Period) -> pd.Timestamp:
    """The instant a period-average or period-stock value refers to.

    One rule, used for both the population anchors and the targets. Mixing two
    conventions — say June 30 for the source and the exact period midpoint for the
    target — leaves a 2.5-day offset that silently biases every interpolated value
    by a couple of days of growth, and makes an annual-to-annual round trip
    inexact for no reason.
    """
    return period.start_time + (period.end_time - period.start_time) / 2


def interpolate_population(
    annual: pd.Series,
    target_index: pd.DatetimeIndex | pd.PeriodIndex,
) -> pd.Series:
    """Log-linearly interpolate annual population onto `target_index`.

    Annual population is treated as a **mid-year** stock, which is what the World
    Bank and most national series report. Anchoring it at 1 January would shift
    every interpolated value by half a year of growth.
    """
    pop = annual.dropna().astype(float).sort_index()
    if pop.empty:
        raise ValueError("population series is empty")
    if (pop <= 0).any():
        raise ValueError("population must be strictly positive")

    if isinstance(pop.index, pd.PeriodIndex):
        anchors = pd.DatetimeIndex([_midpoint(p) for p in pop.index])
    else:
        anchors = pd.DatetimeIndex(
            [_midpoint(pd.Period(year=int(y), freq="Y")) for y in pd.DatetimeIndex(pop.index).year]
        )

    log_pop = pd.Series(np.log(pop.to_numpy()), index=anchors).sort_index()
    log_pop = log_pop[~log_pop.index.duplicated(keep="last")]

    if isinstance(target_index, pd.PeriodIndex):
        stamps = pd.DatetimeIndex([_midpoint(p) for p in target_index])
    else:
        stamps = pd.DatetimeIndex(target_index)

    combined = log_pop.reindex(log_pop.index.union(stamps)).interpolate(method="time")
    # Outside the published range, hold the end growth rate flat rather than
    # extrapolating a trend the source does not support.
    combined = combined.ffill().bfill()

    out = pd.Series(np.exp(combined.reindex(stamps).to_numpy()), index=target_index)
    return out.rename("population")


def to_per_capita(
    level: pd.Series,
    annual_population: pd.Series,
) -> pd.Series:
    """Divide a level series by population interpolated to its own index."""
    pop = interpolate_population(annual_population, level.index)
    out = level.astype(float) / pop
    return out.rename(f"{level.name or 'value'}_pc")
