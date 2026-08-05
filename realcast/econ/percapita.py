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

    # Backward extrapolation is refused; forward is allowed and flagged.
    #
    # These are not symmetric. Population is published with a lag, so a nowcast
    # legitimately needs to run a few months past the last annual figure, and
    # holding the last level flat over that span is a small, bounded, stated
    # assumption. Reaching *backwards* before the series starts is different: it
    # invents decades of demographic history, and the resulting per-capita series
    # is wrong by however much the population actually changed — silently, and
    # with a completely plausible magnitude.
    # The boundary is the *start of the first covered period*, not its mid-year
    # anchor. A Q1 target sits in February while the annual anchor sits in July, so
    # testing against the anchor would reject the first quarter of a year the
    # population series genuinely covers. Within a covered year the value is being
    # interpolated toward that year's own figure; only dates before the series
    # begins are fabrication.
    if isinstance(pop.index, pd.PeriodIndex):
        earliest_covered = pop.index.min().start_time
    else:
        earliest_covered = anchors.min() - pd.Timedelta(days=183)

    before = stamps[stamps < earliest_covered]
    if len(before):
        raise ValueError(
            f"{len(before)} target date(s) fall before the population series begins "
            f"({earliest_covered.date()}; earliest requested {before.min().date()}). "
            "Refusing to extrapolate backwards — trim the series to the population's "
            "coverage instead."
        )

    combined = log_pop.reindex(log_pop.index.union(stamps)).interpolate(method="time").ffill()

    out = pd.Series(np.exp(combined.reindex(stamps).to_numpy()), index=target_index)
    return out.rename("population")


def forward_extrapolated_days(
    annual: pd.Series, target_index: pd.DatetimeIndex | pd.PeriodIndex
) -> int:
    """How far past the population series the target reaches. Reported in provenance.

    Zero on a historical build. A large number means the per-capita denominator is
    being held flat over a long stretch, which is worth a reviewer's attention
    rather than being buried in the method.
    """
    pop = annual.dropna()
    if pop.empty:
        return 0
    last = max(_midpoint(p) for p in pop.index) if isinstance(pop.index, pd.PeriodIndex) else (
        pd.DatetimeIndex(pop.index).max()
    )
    stamps = (
        pd.DatetimeIndex([_midpoint(p) for p in target_index])
        if isinstance(target_index, pd.PeriodIndex)
        else pd.DatetimeIndex(target_index)
    )
    return int(max(0, (stamps.max() - last).days))


def to_per_capita(
    level: pd.Series,
    annual_population: pd.Series,
) -> pd.Series:
    """Divide a level series by population interpolated to its own index."""
    pop = interpolate_population(annual_population, level.index)
    out = level.astype(float) / pop
    return out.rename(f"{level.name or 'value'}_pc")
