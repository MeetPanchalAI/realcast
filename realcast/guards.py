"""Identity checks that are asserted, not trusted.

Every failure this module catches is *silent*. A series deflated by the wrong CPI
still looks like an economy. A bridge fitted across mismatched price bases still
produces a plausible elasticity. A benchmarking step that quietly failed to
reconcile still yields a smooth, believable path. None of them raise on their
own, none show up in a plot, and all of them mean the number is wrong.

So each one is checked explicitly, and each check raises rather than warns. A
warning in a scheduled job that nobody reads is the same as no check at all.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from realcast.econ.deflate import Deflator
from realcast.econ.tempdisagg import Aggregation, benchmark_error


class IdentityViolation(AssertionError):
    """A stated invariant of the pipeline does not hold."""


@dataclass(frozen=True)
class PriceBasis:
    """The price basis a built series was deflated on.

    Written next to Stage 1's output and re-read by Stage 2. Comparing these is
    the whole mechanism behind the shared-CPI rule.
    """

    fingerprint: str
    base_period: str
    source_code: str
    currency: str

    @classmethod
    def of(cls, deflator: Deflator, currency: str) -> PriceBasis:
        return cls(
            fingerprint=deflator.fingerprint,
            base_period=deflator.base_period,
            source_code=deflator.source_code,
            currency=currency,
        )

    def to_dict(self) -> dict[str, str]:
        return {
            "fingerprint": self.fingerprint,
            "base_period": self.base_period,
            "source_code": self.source_code,
            "currency": self.currency,
        }


def assert_same_price_basis(left: PriceBasis, right: PriceBasis, *, context: str) -> None:
    """Refuse to combine two series that were not deflated identically."""
    if left.currency != right.currency:
        raise IdentityViolation(
            f"{context}: currencies differ ({left.currency} vs {right.currency}). "
            "Every channel must be in the same local currency before anything is combined."
        )
    if left.base_period != right.base_period:
        raise IdentityViolation(
            f"{context}: CPI base periods differ ({left.base_period} vs {right.base_period}). "
            "Two series on different bases have a constant ratio between them that a "
            "regression will absorb into its intercept and never report."
        )
    if left.fingerprint != right.fingerprint:
        raise IdentityViolation(
            f"{context}: CPI fingerprints differ ({left.fingerprint} vs {right.fingerprint}), "
            f"sources {left.source_code!r} vs {right.source_code!r}. Rebuild both stages "
            "against one CPI — a bridge across two price indices fits the wedge between "
            "them and reports it as economics."
        )


def assert_not_producer_real(series_name: str, notes: str) -> None:
    """Reject a series that is already deflated by the producer.

    Published *real* GDP is deflated by the **GDP deflator**, a different basket
    from the CPI: it carries investment, government and exports, and excludes
    imports. Survey income can only ever be CPI-deflated. Bridging a
    deflator-deflated GDP against a CPI-deflated survey measures the gap between
    two price indices. So nominal GDP is taken and deflated here instead.
    """
    haystack = f"{series_name} {notes}".lower()
    for flag in ("chain", "constant price", "real,", "volume", "kp2", "deflator"):
        if flag in haystack:
            raise IdentityViolation(
                f"{series_name!r} looks like a producer-deflated real series (matched "
                f"{flag!r}). Use the nominal series — this pipeline deflates by CPI itself "
                "so that GDP and survey income share one price basis."
            )


def assert_benchmarked(
    fitted: pd.Series,
    benchmarks: pd.Series,
    *,
    high_freq: str,
    aggregation: Aggregation = "average",
    tolerance: float = 1e-6,
    context: str = "benchmarking",
) -> pd.Series:
    """Verify a Denton/BFL step actually reconciled. Returns the errors."""
    errors = benchmark_error(fitted, benchmarks, high_freq=high_freq, aggregation=aggregation)
    worst = float(errors.abs().max()) if not errors.empty else 0.0
    if worst > tolerance:
        where = errors.abs().idxmax()
        raise IdentityViolation(
            f"{context}: benchmark not satisfied — worst relative error {worst:.3e} at "
            f"{where} (tolerance {tolerance:.0e}). The solver returned a series that does "
            "not reconcile, which is indistinguishable from a correct one by eye."
        )
    return errors


def assert_no_future_leak(series: pd.Series, as_of: pd.Timestamp, *, context: str) -> None:
    """A nowcast may not contain observations dated after the run.

    Catches an off-by-one in date assignment or a centred filter that reached
    past the sample edge — both of which flatter a backtest and mislead live.
    """
    if series.empty:
        return
    index = (
        series.index.to_timestamp(how="end")
        if isinstance(series.index, pd.PeriodIndex)
        else pd.DatetimeIndex(series.index)
    )
    ahead = index[index > pd.Timestamp(as_of).normalize()]
    if len(ahead):
        raise IdentityViolation(
            f"{context}: {len(ahead)} observation(s) dated after the run date "
            f"({as_of.date()}), latest {ahead.max().date()}. Something is reading forward."
        )


def assert_positive(series: pd.Series, *, context: str) -> None:
    """Real per-capita levels are strictly positive; a zero means a failed join."""
    if series.empty:
        raise IdentityViolation(f"{context}: series is empty")
    bad = series[~(series > 0) | ~np.isfinite(series)]
    if len(bad):
        raise IdentityViolation(
            f"{context}: {len(bad)} non-positive or non-finite value(s), first at "
            f"{bad.index[0]}. Usually a reindex that silently produced NaN."
        )
