"""Predictor construction and the sign-constrained combination.

Two ideas carry this module, and both are about refusing to let the fit invent
things.

**Strictly causal transforms.** Every predictor is a trailing window or a backward
lag. There are no centred moving averages, no two-sided filters, and no
interpolation across the sample edge. This is not a stylistic preference: a
centred filter at the last observation quietly uses data that will not exist at
run time, and the resulting backtest looks *better* than the live system will
ever be, with nothing to indicate why.

**Sign-constrained ridge.** Each indicator is admitted with a pre-committed
mechanism: household income moves *with* real GDP per capita; official wages move
*with* it too. If the data fits the opposite sign, that is not a discovery on a
few dozen noisy observations — it is the fit chasing noise. So a coefficient that
violates its declared sign is driven to exactly zero rather than shrunk toward it.
The indicator drops out and says so, instead of contributing backwards.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd


# --------------------------------------------------------------------------
# Causal transforms
# --------------------------------------------------------------------------

def trailing_mean(series: pd.Series, window: int) -> pd.Series:
    """Mean of the last `window` observations, inclusive of the current one."""
    return series.rolling(window, min_periods=window).mean().rename(f"{series.name}_ma{window}")


def backward_lag(series: pd.Series, periods: int) -> pd.Series:
    return series.shift(periods).rename(f"{series.name}_lag{periods}")


def trailing_growth(series: pd.Series, periods: int) -> pd.Series:
    """Log change over the last `periods`. Backward-looking by construction."""
    positive = series.where(series > 0)
    return (np.log(positive) - np.log(positive.shift(periods))).rename(
        f"{series.name}_dlog{periods}"
    )


def causal_features(
    series: pd.Series,
    *,
    windows: tuple[int, ...] = (3, 6, 12),
    lags: tuple[int, ...] = (1, 2, 3),
) -> pd.DataFrame:
    """Build the full causal predictor set for one indicator."""
    columns: dict[str, pd.Series] = {"level": series}
    for w in windows:
        columns[f"ma{w}"] = trailing_mean(series, w)
        columns[f"dlog{w}"] = trailing_growth(series, w)
    for lag in lags:
        columns[f"lag{lag}"] = backward_lag(series, lag)
    frame = pd.DataFrame(columns)
    frame.columns = [f"{series.name or 'x'}__{c}" for c in frame.columns]
    return frame


# --------------------------------------------------------------------------
# Screening
# --------------------------------------------------------------------------

@dataclass
class Screen:
    kept: list[str]
    dropped: dict[str, str]
    correlations: dict[str, float]


def screen_directional(
    predictors: pd.DataFrame,
    target: pd.Series,
    *,
    expected_sign: int = 1,
    min_abs_correlation: float = 0.15,
    min_observations: int = 24,
) -> Screen:
    """Keep predictors correlated with the target *in the expected direction*.

    Screening on |correlation| alone would admit a predictor that moves
    confidently the wrong way, and the ridge would then be asked to reconcile a
    predictor whose mechanism it contradicts.
    """
    kept: list[str] = []
    dropped: dict[str, str] = {}
    correlations: dict[str, float] = {}

    for column in predictors.columns:
        pair = pd.concat([predictors[column], target], axis=1).dropna()
        if len(pair) < min_observations:
            dropped[column] = f"only {len(pair)} overlapping observations"
            continue
        x, y = pair.iloc[:, 0].to_numpy(), pair.iloc[:, 1].to_numpy()
        if np.std(x) == 0 or np.std(y) == 0:
            dropped[column] = "no variation"
            continue
        r = float(np.corrcoef(x, y)[0, 1])
        correlations[column] = r
        if expected_sign and np.sign(r) != np.sign(expected_sign):
            dropped[column] = f"correlation {r:+.3f} has the wrong sign"
            continue
        if abs(r) < min_abs_correlation:
            dropped[column] = f"|correlation| {abs(r):.3f} below {min_abs_correlation}"
            continue
        kept.append(column)

    return Screen(kept=kept, dropped=dropped, correlations=correlations)


# --------------------------------------------------------------------------
# Sign-constrained ridge
# --------------------------------------------------------------------------

@dataclass
class RidgeFit:
    coefficients: pd.Series
    intercept: float
    alpha: float
    observations: int
    r_squared: float
    zeroed: list[str] = field(default_factory=list)

    def predict(self, predictors: pd.DataFrame) -> pd.Series:
        active = [c for c in self.coefficients.index if c in predictors.columns]
        contribution = predictors[active].to_numpy() @ self.coefficients[active].to_numpy()
        return pd.Series(contribution + self.intercept, index=predictors.index, name="fitted")


def sign_constrained_ridge(
    predictors: pd.DataFrame,
    target: pd.Series,
    *,
    signs: dict[str, int] | None = None,
    alpha: float = 1.0,
    max_passes: int = 25,
) -> RidgeFit:
    """Ridge regression in which no coefficient may violate its declared sign.

    Solved as an active set: fit, find the worst sign violation, pin that
    coefficient at exactly zero, refit on the remainder, repeat. Pinning to zero
    rather than clipping matters — a clipped coefficient still consumes variance
    that then gets misattributed to whatever it is correlated with.

    Predictors are standardised before the penalty is applied, so `alpha` shrinks
    every coefficient comparably regardless of its units.
    """
    frame = pd.concat([predictors, target.rename("__target__")], axis=1).dropna()
    if frame.empty or frame.shape[1] < 2:
        raise ValueError("no overlapping observations between predictors and target")

    names = [c for c in predictors.columns if c in frame.columns]
    signs = signs or {}
    excluded: set[str] = set()

    for _ in range(max_passes):
        active = [n for n in names if n not in excluded]
        if not active:
            break
        coefficients, intercept = _fit_standardised_ridge(
            frame[active], frame["__target__"], alpha
        )
        violations = {
            name: value
            for name, value in coefficients.items()
            if signs.get(name, 0) and np.sign(value) != np.sign(signs[name]) and value != 0
        }
        if not violations:
            break
        excluded.add(max(violations, key=lambda k: abs(violations[k])))
    else:  # pragma: no cover - convergence bounded by predictor count
        active = [n for n in names if n not in excluded]
        coefficients, intercept = _fit_standardised_ridge(
            frame[active], frame["__target__"], alpha
        )

    full = pd.Series(0.0, index=names, name="coefficient")
    for name, value in coefficients.items():
        full[name] = value

    fitted = frame[names].to_numpy() @ full.to_numpy() + intercept
    residual = frame["__target__"].to_numpy() - fitted
    total = float(((frame["__target__"] - frame["__target__"].mean()) ** 2).sum())
    r_squared = float(1 - (residual**2).sum() / total) if total > 0 else 0.0

    return RidgeFit(
        coefficients=full,
        intercept=float(intercept),
        alpha=alpha,
        observations=int(len(frame)),
        r_squared=r_squared,
        zeroed=sorted(excluded),
    )


def _fit_standardised_ridge(
    predictors: pd.DataFrame, target: pd.Series, alpha: float
) -> tuple[pd.Series, float]:
    x = predictors.to_numpy(dtype=float)
    y = target.to_numpy(dtype=float)
    mean, sd = x.mean(axis=0), x.std(axis=0, ddof=0)
    sd = np.where(sd == 0, 1.0, sd)
    xs = (x - mean) / sd
    y_mean = y.mean()

    gram = xs.T @ xs + alpha * np.eye(xs.shape[1])
    beta_std = np.linalg.solve(gram, xs.T @ (y - y_mean))

    beta = beta_std / sd
    intercept = float(y_mean - beta @ mean)
    return pd.Series(beta, index=predictors.columns), intercept
