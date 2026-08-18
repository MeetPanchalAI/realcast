"""Harmonising the four channels into one nowcast.

By the time anything reaches here, every channel is already **real, per-capita,
in the same local currency, deflated by the same CPI at the same base, and
deseasonalised**. That is the entire purpose of everything upstream: the
combination step is only legitimate because the things being combined are
commensurable, and `guards` has checked that rather than assumed it.

What each channel contributes:

* **Stage 1** (quarterly GDP + annual anchor) — the level and the trend. It is
  authoritative and it is also stale, ending at the last published quarter.
* **Official monthly wages** — shape, at monthly resolution, usually published
  faster than national accounts.
* **Household surveys** — shape at the recent edge, sometimes daily. The only
  channel with anything to say about the last few weeks.

The combination is a **bridge equation**: regress Stage 1's log level on causal
transforms of the indicators over their overlap, then use that fitted relation to
carry the series forward past Stage 1's end. Where Stage 1 exists it is reported
unchanged — the indicators never overwrite national accounts. Only the tail is
modelled.

At the splice the residual is carried forward and decayed. Without it the nowcast
steps discontinuously at the join, and that step is an artefact of where the data
happens to end, not an economic event.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from realcast.model import RidgeFit, causal_features, screen_directional, sign_constrained_ridge
from realcast.stage1 import Stage1Result
from realcast.stage2 import Stage2Result

log = logging.getLogger(__name__)

# How fast the splice residual fades, in days. Roughly a quarter: long enough
# that the join is smooth, short enough that a months-old residual is not still
# steering the estimate.
RESIDUAL_HALF_LIFE_DAYS = 90.0


@dataclass
class Nowcast:
    """The harmonised series and an account of how each channel was used."""

    series: pd.Series
    source: pd.Series  # per-date: "stage1" or "nowcast"
    channels_used: list[str] = field(default_factory=list)
    channels_rejected: dict[str, str] = field(default_factory=dict)
    fit: RidgeFit | None = None
    provenance: dict = field(default_factory=dict)

    @property
    def nowcast_from(self) -> pd.Timestamp | None:
        extended = self.source[self.source == "nowcast"]
        return extended.index[0] if len(extended) else None

    def to_frame(self) -> pd.DataFrame:
        return pd.DataFrame({"real_gdp_pc_lcu": self.series, "source": self.source})


def harmonise(
    stage1: Stage1Result,
    stage2: Stage2Result,
    *,
    as_of: pd.Timestamp | None = None,
    alpha: float = 1.0,
) -> Nowcast:
    """Combine Stage 1 with every usable indicator into one daily series."""
    as_of = pd.Timestamp(as_of or pd.Timestamp.utcnow().tz_localize(None)).normalize()
    anchor = stage1.daily.dropna()
    if anchor.empty:
        raise ValueError("Stage 1 produced no daily series; nothing to harmonise")

    indicators, rejected, reach = _collect_indicators(stage1, stage2, anchor.index, as_of)

    provenance: dict = {
        "anchor_last": str(anchor.index[-1].date()),
        "as_of": str(as_of.date()),
        "indicators_offered": len(indicators) + len(rejected),
        "indicators_used": 0,
    }

    if not indicators:
        # Stage-1-only is a legitimate outcome, not a failure: the level and trend
        # are still real GDP per capita on the right price basis. It is simply not
        # extended past the last published quarter, and says so.
        log.info("no usable indicator; reporting Stage 1 alone")
        return Nowcast(
            series=anchor,
            source=pd.Series("stage1", index=anchor.index, name="source"),
            channels_rejected=rejected,
            provenance={**provenance, "note": "Stage 1 only — no indicator extended the series"},
        )

    features = pd.concat(indicators.values(), axis=1).sort_index()
    target = np.log(anchor)

    # Indicators are pre-committed to move *with* real GDP per capita, so the
    # screen is directional and every surviving coefficient is sign-constrained.
    screen = screen_directional(features, target, expected_sign=1)
    provenance["predictors_screened_out"] = screen.dropped
    if not screen.kept:
        return Nowcast(
            series=anchor,
            source=pd.Series("stage1", index=anchor.index, name="source"),
            channels_rejected={**rejected, "all_predictors": "none survived directional screening"},
            provenance={**provenance, "note": "Stage 1 only — every predictor failed screening"},
        )

    kept = features[screen.kept]
    fit = sign_constrained_ridge(
        kept, target, signs={c: 1 for c in screen.kept}, alpha=alpha
    )
    provenance["indicators_used"] = len({c.split("__")[0] for c in screen.kept})
    provenance["ridge"] = {
        "alpha": fit.alpha,
        "observations": fit.observations,
        "r_squared": fit.r_squared,
        "coefficients_zeroed_by_sign_constraint": fit.zeroed,
        "coefficients": {k: float(v) for k, v in fit.coefficients.items() if v != 0},
    }

    # Stop where the channels that actually survived screening stop speaking. An
    # indicator forward-filled long past its last release contributes a constant,
    # and every day of that is reported as `nowcast` while carrying no information.
    used_channels = {c.split("__")[0] for c in screen.kept}
    horizon = min(as_of, max(reach[c] for c in used_channels if c in reach))
    if horizon < as_of:
        provenance["horizon_capped_to"] = str(horizon.date())
        provenance["horizon_capped_reason"] = (
            "the last channel to survive screening was last observed well before the run "
            "date; days past this would be a forward-filled constant reported as a nowcast"
        )

    series, source = _splice(anchor, kept, fit, horizon)
    provenance["nowcast_days"] = int((source == "nowcast").sum())

    return Nowcast(
        series=series,
        source=source,
        channels_used=sorted({c.split("__")[0] for c in screen.kept}),
        channels_rejected=rejected,
        fit=fit,
        provenance=provenance,
    )


def _last_real_observation(series: pd.Series) -> pd.Timestamp:
    """When this indicator was last actually observed, before any forward fill."""
    s = series.dropna()
    index = s.index.to_timestamp(how="end") if isinstance(s.index, pd.PeriodIndex) else s.index
    return pd.DatetimeIndex(index).normalize().max()


def _carry_grace(series: pd.Series) -> pd.Timedelta:
    """How far past its last observation an indicator may still carry the series.

    One publication interval, measured from the indicator's own history rather
    than assumed: a quarterly survey may reasonably speak for the quarter that has
    not been released yet, a monthly one for a month. Capped at a quarter, because
    past that the forward fill is the only thing talking.
    """
    s = series.dropna()
    index = s.index.to_timestamp(how="end") if isinstance(s.index, pd.PeriodIndex) else s.index
    index = pd.DatetimeIndex(index).normalize().sort_values()
    if len(index) < 2:
        return pd.Timedelta(days=31)
    spacing = pd.Series(index).diff().dropna().median()
    return min(max(spacing, pd.Timedelta(days=7)), pd.Timedelta(days=92))


def _collect_indicators(
    stage1: Stage1Result,
    stage2: Stage2Result,
    anchor_index: pd.DatetimeIndex,
    as_of: pd.Timestamp,
) -> tuple[dict[str, pd.DataFrame], dict[str, str], dict[str, pd.Timestamp]]:
    """Build the causal feature block for each channel that qualifies.

    Also returns, per indicator, the furthest date it can honestly speak to: its
    last real observation plus one publication interval. `_to_daily` forward-fills
    every indicator to the run date, so without this the ridge keeps predicting
    long after the last observation — Argentina's EPH ended June 2025 and the
    series ran to August 2026, 410 days in which the only input was a repeated
    value. That stretch was labelled `nowcast` and was indistinguishable in the
    output from a genuinely informed one.
    """
    # The union of the anchor's dates and everything after it up to the run date:
    # the tail is exactly where the indicators have to do their work.
    span = pd.date_range(anchor_index[0], max(anchor_index[-1], as_of), freq="D")

    anchor_end = anchor_index[-1]
    indicators: dict[str, pd.DataFrame] = {}
    rejected: dict[str, str] = {}
    reach: dict[str, pd.Timestamp] = {}

    if stage1.wage_indicator is not None and not stage1.wage_indicator.empty:
        wage = _to_daily(stage1.wage_indicator, span).rename("wage")
        stale = _staleness_reason(stage1.wage_indicator, anchor_end)
        if stale:
            rejected["wage"] = stale
        elif wage.notna().sum() >= 60:
            indicators["wage"] = causal_features(wage)
            reach["wage"] = _last_real_observation(stage1.wage_indicator) + _carry_grace(
                stage1.wage_indicator
            )
        else:
            rejected["wage"] = "fewer than 60 daily observations after alignment"

    for result in stage2.surveys:
        if not result.usable:
            reason = result.provenance.get("bridge") or result.provenance.get("error", "unusable")
            rejected[f"survey:{result.name}"] = str(reason)
            continue
        assert result.bridged is not None
        stale = _staleness_reason(result.bridged, anchor_end)
        if stale:
            rejected[f"survey:{result.name}"] = stale
            continue
        name = f"survey_{_slug(result.name)}"
        daily = _to_daily(result.bridged, span).rename(name)
        if daily.notna().sum() < 30:
            rejected[f"survey:{result.name}"] = "fewer than 30 daily observations after alignment"
            continue
        indicators[name] = causal_features(daily)
        reach[name] = _last_real_observation(result.bridged) + _carry_grace(result.bridged)

    return indicators, rejected, reach


def _staleness_reason(indicator: pd.Series, anchor_end: pd.Timestamp) -> str:
    """Why this indicator cannot extend the anchor, or "" if it can.

    An indicator whose last real observation predates the anchor's end carries no
    information the anchor does not already have. `_to_daily` forward-fills it to the
    run date, so every causal feature over the tail is a constant — the ridge then
    predicts a flat path, `_splice` labels it `nowcast`, and the result is the anchor's
    last value with the join residual decaying off it. That passes the bridge gate (a
    long history correlates with Stage 1 beautifully), passes directional screening,
    and reports `indicators_used: 1`. Nothing in the output distinguishes it from a
    real nowcast.

    Which is the failure this pipeline refuses everywhere else: `discover` enumerates
    rather than generates so a stale file list cannot masquerade as fresh data, and
    `harmonise` says "Stage 1 only" out loud rather than implying coverage it lacks. A
    survey three years behind the national accounts is the same lie at a later stage,
    so it is rejected here instead of extrapolated.
    """
    observed = indicator.dropna()
    if observed.empty:
        return "no observations"
    index = observed.index
    last = (
        index.to_timestamp(how="end")[-1]
        if isinstance(index, pd.PeriodIndex)
        else pd.DatetimeIndex(index)[-1]
    ).normalize()
    if last > anchor_end:
        return ""
    behind = (anchor_end - last).days
    return (
        f"last observation {last.date()} is {behind} day(s) before the Stage 1 anchor "
        f"ends ({anchor_end.date()}), so it cannot extend the series — forward-filling "
        f"it would report a flat extrapolation as a nowcast"
    )


def _to_daily(series: pd.Series, span: pd.DatetimeIndex) -> pd.Series:
    """Put an indicator on the daily grid without inventing observations.

    Values are forward-filled from the last actual observation, never
    interpolated *between* an observation and a later one — interpolating would
    push future information backwards, which is the one thing a nowcast must not
    do. A forward fill only ever repeats what was already known.
    """
    s = series.dropna().astype(float)
    if isinstance(s.index, pd.PeriodIndex):
        s.index = s.index.to_timestamp(how="end").normalize()
    else:
        s.index = pd.DatetimeIndex(s.index).normalize()
    s = s[~s.index.duplicated(keep="last")].sort_index()
    return s.reindex(s.index.union(span)).ffill().reindex(span)


def _splice(
    anchor: pd.Series,
    predictors: pd.DataFrame,
    fit: RidgeFit,
    as_of: pd.Timestamp,
) -> tuple[pd.Series, pd.Series]:
    """Report Stage 1 where it exists; carry it forward with the fit where it does not."""
    predicted_log = fit.predict(predictors).dropna()
    anchor_end = anchor.index[-1]

    tail_index = predicted_log.index[
        (predicted_log.index > anchor_end) & (predicted_log.index <= as_of)
    ]
    if len(tail_index) == 0:
        return anchor.rename("real_gdp_pc_lcu"), pd.Series(
            "stage1", index=anchor.index, name="source"
        )

    # Residual at the join, decayed forward. A hard splice would put a step at
    # the join that looks exactly like an economic event and is not one.
    overlap = predicted_log.index.intersection(anchor.index)
    residual = 0.0
    if len(overlap):
        recent = overlap[-30:]
        residual = float((np.log(anchor.reindex(recent)) - predicted_log.reindex(recent)).mean())

    days_out = (tail_index - anchor_end).days.to_numpy(dtype=float)
    decay = np.exp(-np.log(2.0) * days_out / RESIDUAL_HALF_LIFE_DAYS)
    tail = pd.Series(
        np.exp(predicted_log.reindex(tail_index).to_numpy() + residual * decay),
        index=tail_index,
    )

    series = pd.concat([anchor, tail]).rename("real_gdp_pc_lcu")
    source = pd.Series(
        ["stage1"] * len(anchor) + ["nowcast"] * len(tail), index=series.index, name="source"
    )
    return series, source


def _slug(name: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in name.strip().lower()).strip("_")
