"""Seasonal adjustment — and the order it has to happen in.

**Deflate first, then deseasonalise.** Quarterly GDP is usually published
seasonally adjusted, but the CPI is *not*. Dividing an adjusted series by an
unadjusted one puts the CPI's own seasonality straight back into "real" GDP.
Doing this in the wrong order produces a series that looks fine, passes every
sanity check, and carries a spurious annual cycle for the rest of the pipeline.

Every channel is therefore re-adjusted *after* CPI division, whatever the
producer's adjustment status was going in.

All filters here are **strictly causal-safe in use**: STL is two-sided by
construction, so the adjusted series is used only for describing history, never
as a predictor at the sample edge. `realcast.model` builds its predictors from
trailing windows and backward lags only.
"""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
from statsmodels.tsa.seasonal import STL

_PERIOD_FOR_FREQ = {"M": 12, "Q": 4, "D": 7}


def _infer_period(index: pd.Index) -> int | None:
    if isinstance(index, pd.PeriodIndex):
        return _PERIOD_FOR_FREQ.get(index.freqstr[0].upper())
    if isinstance(index, pd.DatetimeIndex):
        freq = pd.infer_freq(index)
        if freq:
            return _PERIOD_FOR_FREQ.get(freq[0].upper())
    return None


def deseasonalise(series: pd.Series, *, period: int | None = None, robust: bool = True) -> pd.Series:
    """Remove the seasonal component, multiplicatively.

    Economic levels scale, so the decomposition runs in logs and the seasonal
    factor is divided out. A series with too few cycles to estimate a season is
    returned unchanged with a warning — silently "adjusting" three observations
    would just be fitting noise and calling it a season.
    """
    s = series.dropna().astype(float).sort_index()
    p = period or _infer_period(s.index)

    if p is None:
        warnings.warn(
            f"cannot infer a seasonal period for {series.name!r}; returning unadjusted",
            stacklevel=2,
        )
        return series
    if len(s) < 2 * p + 1:
        warnings.warn(
            f"{series.name!r} has {len(s)} observations, fewer than the {2 * p + 1} needed "
            f"for a period-{p} decomposition; returning unadjusted",
            stacklevel=2,
        )
        return series
    if (s <= 0).any():
        warnings.warn(
            f"{series.name!r} has non-positive values; using additive adjustment",
            stacklevel=2,
        )
        result = STL(s.to_numpy(), period=p, robust=robust).fit()
        adjusted = s.to_numpy() - result.seasonal
    else:
        result = STL(np.log(s.to_numpy()), period=p, robust=robust).fit()
        adjusted = np.exp(np.log(s.to_numpy()) - result.seasonal)

    out = pd.Series(adjusted, index=s.index).reindex(series.index)
    return out.rename(f"{series.name or 'value'}_sa")


def seasonal_strength(series: pd.Series, *, period: int | None = None) -> float:
    """Share of variance the seasonal component explains, in [0, 1].

    Reported in provenance so a reviewer can see how much work adjustment did.
    A strength near zero on a series that should be seasonal usually means the
    producer already adjusted it — worth knowing before deflation reintroduces
    the CPI's own cycle.
    """
    s = series.dropna().astype(float).sort_index()
    p = period or _infer_period(s.index)
    if p is None or len(s) < 2 * p + 1 or (s <= 0).any():
        return float("nan")
    result = STL(np.log(s.to_numpy()), period=p, robust=True).fit()
    resid_var = float(np.var(result.resid))
    seasonal_plus_resid = float(np.var(result.seasonal + result.resid))
    if seasonal_plus_resid == 0:
        return 0.0
    return float(max(0.0, 1.0 - resid_var / seasonal_plus_resid))
