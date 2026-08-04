"""Bridging a survey series onto the Stage 1 target.

A survey measures household income; Stage 1 measures real GDP per capita. They
covary strongly but they are not the same quantity and not on the same scale, so
the survey is mapped onto Stage 1 by a regression fitted over their overlap:

    log(stage1_t) = a + b · log(survey_t) + e_t

Estimated in logs because both are positive levels whose relationship is closer
to proportional than additive, and because a log-log slope is a readable
elasticity rather than a units-dependent number.

The bridge is **gated**, and this matters more than the fit itself. A survey with
too short an overlap, a wrong-signed slope, or no explanatory power gets
rejected. The failure mode being guarded against is a bridge that fits *something*
— on twelve noisy points almost any two series correlate — and then dresses up
sampling noise as economic signal, at exactly the recent edge where the survey is
the only source with anything to say.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd


@dataclass
class Bridge:
    """A fitted survey → Stage 1 map, with the evidence for trusting it."""

    intercept: float
    slope: float
    r_squared: float
    overlap: int
    residual_sd: float
    correlation: float
    accepted: bool
    reasons: list[str] = field(default_factory=list)

    def apply(self, survey: pd.Series) -> pd.Series:
        """Map a survey series onto the Stage 1 scale."""
        if not self.accepted:
            raise ValueError(
                "refusing to apply a rejected bridge: " + "; ".join(self.reasons)
            )
        positive = survey.astype(float)
        positive = positive[positive > 0]
        mapped = np.exp(self.intercept + self.slope * np.log(positive.to_numpy()))
        return pd.Series(mapped, index=positive.index, name="survey_bridged")

    @property
    def verdict(self) -> str:
        if self.accepted:
            return f"accepted (b={self.slope:.3f}, R²={self.r_squared:.3f}, n={self.overlap})"
        return "rejected: " + "; ".join(self.reasons)


def fit_bridge(
    survey: pd.Series,
    target: pd.Series,
    *,
    min_overlap: int = 24,
    min_r_squared: float = 0.10,
    require_positive_slope: bool = True,
) -> Bridge:
    """Fit and gate the survey → target bridge.

    `require_positive_slope` encodes a pre-committed mechanism: household income
    and real GDP per capita move together. A fitted negative slope does not
    overturn that — it says the fit found noise, so the bridge is rejected rather
    than shipped with an inverted sign.
    """
    survey_aligned, target_aligned = _align(survey, target)
    n = len(survey_aligned)
    reasons: list[str] = []

    if n < min_overlap:
        return Bridge(
            intercept=float("nan"),
            slope=float("nan"),
            r_squared=float("nan"),
            overlap=n,
            residual_sd=float("nan"),
            correlation=float("nan"),
            accepted=False,
            reasons=[f"overlap of {n} points is below the {min_overlap} required"],
        )

    x = np.log(survey_aligned.to_numpy())
    y = np.log(target_aligned.to_numpy())

    slope, intercept = np.polyfit(x, y, 1)
    fitted = intercept + slope * x
    residuals = y - fitted
    total_ss = float(((y - y.mean()) ** 2).sum())
    r_squared = float(1.0 - (residuals**2).sum() / total_ss) if total_ss > 0 else 0.0
    correlation = float(np.corrcoef(x, y)[0, 1]) if np.std(x) > 0 else float("nan")

    if require_positive_slope and slope <= 0:
        reasons.append(
            f"slope is {slope:.3f}; income and real GDP/cap must move together, so a "
            "non-positive slope means the fit found noise"
        )
    if not np.isfinite(r_squared) or r_squared < min_r_squared:
        reasons.append(f"R² of {r_squared:.3f} is below the {min_r_squared} floor")

    return Bridge(
        intercept=float(intercept),
        slope=float(slope),
        r_squared=r_squared,
        overlap=n,
        residual_sd=float(np.std(residuals, ddof=2)) if n > 2 else float("nan"),
        correlation=correlation,
        accepted=not reasons,
        reasons=reasons,
    )


def _align(survey: pd.Series, target: pd.Series) -> tuple[pd.Series, pd.Series]:
    """Align on the shared index, keeping only strictly positive pairs."""
    s = _to_timestamp_index(survey.astype(float))
    t = _to_timestamp_index(target.astype(float))
    # If the survey is coarser than the target (monthly survey, daily target),
    # compare on the survey's own dates only — never interpolate a survey onto
    # dates it did not observe and then fit to the interpolation.
    joined = pd.concat([s.rename("survey"), t.rename("target")], axis=1, join="inner").dropna()
    joined = joined[(joined["survey"] > 0) & (joined["target"] > 0)]
    return joined["survey"], joined["target"]


def _to_timestamp_index(series: pd.Series) -> pd.Series:
    if isinstance(series.index, pd.PeriodIndex):
        out = series.copy()
        out.index = series.index.to_timestamp(how="end").normalize()
        return out
    out = series.copy()
    out.index = pd.DatetimeIndex(series.index).normalize()
    return out
