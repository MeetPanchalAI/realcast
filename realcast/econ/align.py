"""Putting independently-built channels on one scale.

Each channel arrives with its own level and its own volatility: a wage index and
a GDP-per-capita series both move with the economy, but neither is measured in
the other's units. Combining them without rescaling lets whichever has the
larger variance dominate for a reason that has nothing to do with information
content.

**Moment matching** is the fix: an affine rescale that forces a channel's mean
*and* standard deviation onto the target over their common span. Matching the
mean alone leaves the variance mismatch; matching both means no channel imports
its own level bias or its own scale.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class MomentMatch:
    """The fitted affine map, kept so it can be reported and re-applied."""

    slope: float
    intercept: float
    overlap: int
    source_mean: float
    source_sd: float
    target_mean: float
    target_sd: float

    def apply(self, series: pd.Series) -> pd.Series:
        return (series.astype(float) * self.slope + self.intercept).rename(series.name)


def moment_match(source: pd.Series, target: pd.Series, *, min_overlap: int = 8) -> MomentMatch:
    """Fit the affine map putting `source` on `target`'s level and scale.

    Both series are aligned on their shared index first, so the moments are
    computed over the *same* periods — matching a source's full-history mean to a
    target's short-history mean would bake in whatever trend separates them.
    """
    a, b = source.astype(float).align(target.astype(float), join="inner")
    pair = pd.concat([a, b], axis=1).dropna()
    if len(pair) < min_overlap:
        raise ValueError(
            f"only {len(pair)} overlapping observations; need {min_overlap} to match moments "
            "reliably. Leave the channel out rather than fitting on a handful of points."
        )

    src, tgt = pair.iloc[:, 0].to_numpy(), pair.iloc[:, 1].to_numpy()
    src_sd, tgt_sd = float(np.std(src, ddof=1)), float(np.std(tgt, ddof=1))
    if src_sd == 0:
        raise ValueError("source series is constant over the overlap; nothing to scale")

    slope = tgt_sd / src_sd
    intercept = float(np.mean(tgt)) - slope * float(np.mean(src))
    return MomentMatch(
        slope=slope,
        intercept=intercept,
        overlap=len(pair),
        source_mean=float(np.mean(src)),
        source_sd=src_sd,
        target_mean=float(np.mean(tgt)),
        target_sd=tgt_sd,
    )


def align_to(source: pd.Series, target: pd.Series, *, min_overlap: int = 8) -> pd.Series:
    """Convenience: fit and apply in one step."""
    return moment_match(source, target, min_overlap=min_overlap).apply(source)
