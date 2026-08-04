"""Demographic raking — controlling for who happened to get surveyed.

The problem this solves is the central one in using survey microdata at high
frequency. On any given day (or thin month) the sample is small and *not random*:
a field crew works one state this week and another next week, urban blocks before
rural ones, and response rates differ by household type. The resulting series
moves with the composition of the sample as much as with income. Left alone, a
nowcast reports "incomes rose 3%" when what actually happened is that the crew
moved to a richer state.

**Raking** (iterative proportional fitting) removes it: reweight each window so
its demographic margins match a fixed reference composition. Whatever varies
between windows is then income, not who answered the door.

The reference composition is the **pooled survey itself** over its full span.
That is a deliberate choice over external census margins: it needs no second
source to go stale, it is automatically expressed in the survey's own categories,
and the quantity being stabilised — *change* between windows — is unaffected by
the reference's own level. What it cannot fix is a bias present in every window
equally; that is a survey-frame problem, not something reweighting reaches.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)


@dataclass
class RakeResult:
    weights: pd.Series
    converged: bool
    iterations: int
    max_margin_error: float
    # Ratio of raked to original weight spread. A large value means raking had to
    # work hard, which is worth surfacing: it says the window was badly skewed.
    weight_inflation: float
    dimensions: list[str] = field(default_factory=list)


def reference_margins(
    frame: pd.DataFrame,
    columns: list[str],
    weights: pd.Series,
) -> dict[str, pd.Series]:
    """The pooled composition every window is raked to.

    One entry per raking dimension, each a weighted share by level summing to 1.
    """
    total = float(weights.sum())
    if total <= 0:
        raise ValueError("pooled survey weights sum to zero; cannot form a reference")

    margins: dict[str, pd.Series] = {}
    for column in columns:
        if column not in frame.columns:
            log.warning("raking dimension %r absent from survey; skipping", column)
            continue
        share = weights.groupby(frame[column].astype("string")).sum() / total
        share = share[share > 0]
        if len(share) < 2:
            log.warning("raking dimension %r has one level only; skipping", column)
            continue
        margins[column] = share
    return margins


def rake(
    frame: pd.DataFrame,
    weights: pd.Series,
    margins: dict[str, pd.Series],
    *,
    max_iter: int = 50,
    tol: float = 1e-4,
    trim: float = 10.0,
) -> RakeResult:
    """Iterative proportional fitting of `weights` onto `margins`.

    Cycles the dimensions, scaling each cell so its weighted share matches the
    reference, until every margin is within `tol`.

    `trim` bounds the **cumulative** adjustment any record receives, relative to
    its original weight — not each iteration's step. Bounding only the per-step
    factor does not bound anything: the steps compound, so a cell needing a
    999× correction reaches it in four passes of a 10× cap. The point of the
    bound is that a nearly-empty cell must not be inflated into dominating the
    window; one household standing in for a whole state yields a number with a
    plausible magnitude and essentially no information.

    When the bound binds, the margins are *not* matched and `converged` is False.
    That is the honest outcome — this window genuinely cannot be reweighted onto
    the reference — and the caller reports it rather than the window being
    silently passed off as balanced.
    """
    original = weights.astype(float).copy()
    w = original.copy()
    usable = {col: share for col, share in margins.items() if col in frame.columns}
    if not usable or w.sum() <= 0:
        return RakeResult(
            weights=w,
            converged=not usable,
            iterations=0,
            max_margin_error=0.0,
            weight_inflation=1.0,
            dimensions=[],
        )

    original_cv = _cv(original)
    keys = {col: frame[col].astype("string") for col in usable}
    converged = False
    error = float("inf")
    iterations = 0

    for iterations in range(1, max_iter + 1):
        previous = w.to_numpy(copy=True)

        for col, target in usable.items():
            key = keys[col]
            total = float(w.sum())
            if total <= 0:
                break
            actual_share = w.groupby(key).sum() / total
            factor = (target / actual_share).replace([np.inf, -np.inf], np.nan)
            # Levels in the window but not the reference (and vice versa) get no
            # adjustment rather than a divide-by-zero.
            factor = factor.reindex(actual_share.index).fillna(1.0)
            w = w * key.map(factor).astype(float).fillna(1.0).to_numpy()

        # Enforce the cumulative bound, then measure convergence on the weights
        # that will actually be returned — measuring before the clip would report
        # a match the caller never receives.
        with np.errstate(divide="ignore", invalid="ignore"):
            ratio = (w / original).replace([np.inf, -np.inf], np.nan).fillna(1.0)
        w = original * ratio.clip(1.0 / trim, trim)

        error = _max_margin_error(w, keys, usable)
        if error < tol:
            converged = True
            break
        if np.allclose(previous, w.to_numpy(), rtol=1e-12, atol=1e-12):
            # Stalled against the trim bound: further passes cannot improve it.
            break

    if not converged:
        log.debug(
            "raking did not converge in %d iteration(s); max margin error %.5f "
            "(the trim bound is the usual cause on a badly skewed window)",
            iterations,
            error,
        )

    return RakeResult(
        weights=w,
        converged=converged,
        iterations=iterations,
        max_margin_error=float(error),
        weight_inflation=float(_cv(w) / original_cv) if original_cv > 0 else 1.0,
        dimensions=list(usable),
    )


def _max_margin_error(
    weights: pd.Series,
    keys: dict[str, pd.Series],
    margins: dict[str, pd.Series],
) -> float:
    total = float(weights.sum())
    if total <= 0:
        return float("inf")
    worst = 0.0
    for col, target in margins.items():
        actual_share = weights.groupby(keys[col]).sum() / total
        gap = (target.reindex(actual_share.index).fillna(0.0) - actual_share).abs().max()
        worst = max(worst, float(gap))
    return worst


def _cv(weights: pd.Series) -> float:
    mean = float(weights.mean())
    return float(weights.std(ddof=0) / mean) if mean else 0.0


def effective_sample_size(weights: pd.Series) -> float:
    """Kish effective sample size: ``(sum w)^2 / sum(w^2)``.

    The honest count for a weighted mean. A window of 800 records whose weights
    are concentrated in 30 of them carries about 30 records' worth of
    information, and a gate on raw row count would wave it through.
    """
    w = weights.astype(float)
    denominator = float((w**2).sum())
    return float(w.sum() ** 2 / denominator) if denominator > 0 else 0.0
