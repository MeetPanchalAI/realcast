"""Temporal disaggregation and benchmarking.

Two classical methods, both posed as equality-constrained quadratic programs and
solved through their KKT system. R's `tempdisagg` is the reference
implementation; there is no maintained Python equivalent, so these are built
from the primary definitions.

* **Denton** (proportional first difference) — reconcile a high-frequency
  indicator to low-frequency benchmarks while preserving its shape. Minimises
  the squared change in the *ratio* of series to indicator, so the correction is
  spread proportionally rather than dumped on one period.

* **Boot–Feibes–Lisman** — construct a smooth high-frequency series from
  low-frequency values alone, with no indicator. Minimises squared second
  differences, giving the smoothest series consistent with the benchmarks.

Both share one solver. The only differences are the penalty order and whether a
proportionality vector is supplied.

A benchmark constraint is applied only where a benchmark exists *and* the
low-frequency period is fully covered by the high-frequency index. Constraining
a partially-observed period would force two months of days to sum to a whole
quarter — a silent, plausible-looking distortion at exactly the recent edge the
nowcast cares about.
"""

from __future__ import annotations

from typing import Literal

import numpy as np
import pandas as pd
from scipy import linalg

Aggregation = Literal["sum", "average"]


def _difference_matrix(n: int, order: int) -> np.ndarray:
    """The `order`-th finite-difference operator on n points, shape (n-order, n)."""
    if n <= order:
        raise ValueError(f"need more than {order} points to take {order} differences, got {n}")
    d = np.eye(n)
    for _ in range(order):
        d = np.diff(d, axis=0)
    return d


def aggregation_matrix(
    high_index: pd.DatetimeIndex,
    low_index: pd.PeriodIndex,
    mode: Aggregation,
    *,
    high_freq: str,
    require_complete: bool = True,
) -> tuple[np.ndarray, np.ndarray]:
    """Build C such that ``C @ x`` aggregates a high-frequency x to low periods.

    `high_freq` is the high-frequency code ("Q", "M", "D") and is **required**
    rather than inferred. A `DatetimeIndex` assembled from period-end timestamps
    carries no `freq`, so inference would fall back to daily and conclude that
    every quarter is missing 88 observations — dropping every constraint and
    returning an unbenchmarked series that looks completely normal.

    Returns ``(C, keep)`` where ``keep`` masks the low periods that got a row.
    Periods with no high-frequency observations — or, when `require_complete`,
    only partial coverage — are dropped rather than constrained on partial data.
    """
    owner = high_index.to_period(low_index.freqstr)
    rows: list[np.ndarray] = []
    keep = np.zeros(len(low_index), dtype=bool)

    for i, period in enumerate(low_index):
        member = np.flatnonzero(owner == period)
        if member.size == 0:
            continue
        if require_complete:
            expected = len(pd.period_range(period.start_time, period.end_time, freq=high_freq))
            if member.size < expected:
                continue
        row = np.zeros(len(high_index))
        row[member] = 1.0 if mode == "sum" else 1.0 / member.size
        rows.append(row)
        keep[i] = True

    if not rows:
        raise ValueError(
            "no low-frequency period is fully covered by the high-frequency index; "
            "nothing can be benchmarked"
        )
    return np.vstack(rows), keep


def _solve_constrained_qp(
    penalty: np.ndarray,
    constraint: np.ndarray,
    targets: np.ndarray,
    proportion: np.ndarray | None = None,
) -> np.ndarray:
    """Minimise ``||penalty @ z||^2`` subject to ``constraint @ x == targets``.

    With ``proportion`` supplied, ``x = proportion * z`` and the penalty acts on
    the ratio z (Denton's proportional variant). Without it, ``x = z``.
    """
    n = penalty.shape[1]
    scale = np.ones(n) if proportion is None else np.asarray(proportion, dtype=float)
    if np.any(~np.isfinite(scale)) or np.any(scale == 0):
        raise ValueError("proportionality vector must be finite and non-zero everywhere")

    c_scaled = constraint * scale  # C @ diag(scale)
    m = c_scaled.shape[0]

    # KKT system: [2 P'P, C'; C, 0] [z; lambda] = [0; y]
    quad = 2.0 * (penalty.T @ penalty)
    kkt = np.zeros((n + m, n + m))
    kkt[:n, :n] = quad
    kkt[:n, n:] = c_scaled.T
    kkt[n:, :n] = c_scaled
    rhs = np.concatenate([np.zeros(n), targets])

    # The KKT matrix is symmetric indefinite (saddle point), so a plain Cholesky
    # is wrong. Try an LU solve, then fall back to least squares if the penalty
    # leaves a direction unconstrained (short series, sparse benchmarks).
    try:
        solution = linalg.solve(kkt, rhs, assume_a="sym")
        if not np.all(np.isfinite(solution)):
            raise linalg.LinAlgError("non-finite solution")
    except (linalg.LinAlgError, ValueError):
        solution, *_ = linalg.lstsq(kkt, rhs)

    return solution[:n] * scale


def denton(
    indicator: pd.Series,
    benchmarks: pd.Series,
    *,
    high_freq: str,
    aggregation: Aggregation = "average",
    order: int = 1,
) -> pd.Series:
    """Benchmark `indicator` to `benchmarks`, preserving sub-period shape.

    `indicator` must have a DatetimeIndex; `benchmarks` a PeriodIndex at the
    coarser frequency. Returns a series on `indicator`'s index that satisfies
    every usable benchmark exactly while staying as close in shape to the
    indicator as the constraints allow.
    """
    ind = indicator.dropna().astype(float).sort_index()
    if not isinstance(ind.index, pd.DatetimeIndex):
        raise TypeError("indicator must be indexed by DatetimeIndex")
    bm = benchmarks.dropna().astype(float).sort_index()
    if not isinstance(bm.index, pd.PeriodIndex):
        raise TypeError("benchmarks must be indexed by PeriodIndex")

    constraint, keep = aggregation_matrix(ind.index, bm.index, aggregation, high_freq=high_freq)
    targets = bm.to_numpy()[keep]

    # Proportional Denton needs a strictly positive indicator: the ratio it
    # smooths is undefined at zero and flips sign across it.
    values = ind.to_numpy()
    if np.any(values <= 0):
        raise ValueError(
            "proportional Denton requires a strictly positive indicator; "
            "got non-positive values (deflate before benchmarking, not after)"
        )

    penalty = _difference_matrix(len(ind), order)
    fitted = _solve_constrained_qp(penalty, constraint, targets, proportion=values)
    return pd.Series(fitted, index=ind.index, name=indicator.name)


def boot_feibes_lisman(
    benchmarks: pd.Series,
    high_index: pd.DatetimeIndex,
    *,
    high_freq: str,
    aggregation: Aggregation = "average",
) -> pd.Series:
    """Smoothest high-frequency series consistent with `benchmarks`.

    Used when there is no sub-period indicator to preserve — for example
    stepping a monthly series down to daily. Minimises squared second
    differences, so the result has no kinks at period boundaries.
    """
    bm = benchmarks.dropna().astype(float).sort_index()
    if not isinstance(bm.index, pd.PeriodIndex):
        raise TypeError("benchmarks must be indexed by PeriodIndex")
    idx = pd.DatetimeIndex(high_index).sort_values()

    constraint, keep = aggregation_matrix(idx, bm.index, aggregation, high_freq=high_freq)
    targets = bm.to_numpy()[keep]
    penalty = _difference_matrix(len(idx), 2)
    fitted = _solve_constrained_qp(penalty, constraint, targets)
    return pd.Series(fitted, index=idx, name=benchmarks.name)


def benchmark_error(
    fitted: pd.Series,
    benchmarks: pd.Series,
    *,
    high_freq: str,
    aggregation: Aggregation = "average",
) -> pd.Series:
    """Relative error of `fitted` against each usable benchmark.

    The build asserts this is ~0. A benchmarking step that quietly fails to
    reconcile still produces a plausible series, so it is checked rather than
    trusted.
    """
    f = fitted.dropna().astype(float).sort_index()
    bm = benchmarks.dropna().astype(float).sort_index()
    constraint, keep = aggregation_matrix(f.index, bm.index, aggregation, high_freq=high_freq)
    achieved = constraint @ f.to_numpy()
    target = bm.to_numpy()[keep]
    with np.errstate(divide="ignore", invalid="ignore"):
        rel = np.where(target != 0, (achieved - target) / target, achieved - target)
    return pd.Series(rel, index=bm.index[keep], name="relative_error")
