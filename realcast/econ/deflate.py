"""CPI deflation — the one operation every channel shares.

The rule the whole system obeys: **every source is divided by the same CPI, at
the same base, in local currency.** Nothing becomes USD or PPP until every
channel is already real and aligned.

Two series deflated by *different* CPIs fail invisibly. They stay plausible;
they just quietly stop meaning the same thing, and any regression between them
fits the wedge between two price indices and reports it as economics. So a
`Deflator` carries a fingerprint, and `realcast.guards` refuses to bridge two
series whose fingerprints differ.

A note on which CPI value to use, because it differs by what is being deflated:

* A **flow over a period** (a quarter of GDP) is deflated by the *average* CPI
  over that period. Using the end-of-period value would deflate January output
  at March prices.
* A **point observation** (one survey record, interviewed on a day) is deflated
  by the CPI *interpolated to that day*. Monthly CPI is a period average, so the
  interpolation is anchored mid-month.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

import numpy as np
import pandas as pd


def _to_period(index: pd.Index, freq: str) -> pd.PeriodIndex:
    if isinstance(index, pd.PeriodIndex):
        return index.asfreq(freq)
    return pd.DatetimeIndex(index).to_period(freq)


@dataclass(frozen=True)
class Deflator:
    """A monthly CPI, rebased to a declared base period.

    `fingerprint` identifies the price basis. It covers the source code, the
    base period, and the actual rebased values — so a CPI revision changes it
    too, and a Stage 2 build against a stale cached Stage 1 is caught.
    """

    monthly: pd.Series  # PeriodIndex[M], base period mean == 100
    base_period: str
    source_code: str
    # "M" when the source is monthly; "Q" when it was interpolated up from
    # quarterly. Part of the fingerprint, because two deflators built from the same
    # code at different source frequencies are not the same price basis.
    source_frequency: str = "M"

    @property
    def interpolated_from_quarterly(self) -> bool:
        return self.source_frequency == "Q"

    @property
    def fingerprint(self) -> str:
        payload = "|".join(
            [
                self.source_code,
                self.base_period,
                self.source_frequency,
                f"{len(self.monthly)}",
                f"{self.monthly.index[0]}",
                f"{self.monthly.index[-1]}",
                f"{float(self.monthly.sum()):.6f}",
            ]
        )
        return hashlib.sha256(payload.encode()).hexdigest()[:16]

    @classmethod
    def build(
        cls,
        cpi: pd.Series,
        base_period: str,
        source_code: str,
        *,
        source_frequency: str = "M",
    ) -> Deflator:
        """Rebase a CPI, interpolating to monthly if the source is quarterly.

        A quarterly source is a real limitation of some agencies (Australia's ABS
        publishes quarterly and IFS carries nothing finer), not a shortcut. It is
        interpolated within-quarter and the fact is recorded on the deflator, so
        provenance can state that the within-quarter price path is an interpolation
        rather than a measurement.
        """
        s = cpi.dropna().astype(float).sort_index()
        if s.empty:
            raise ValueError("CPI series is empty")

        freq = source_frequency.upper()[0]
        if freq == "Q":
            quarterly = s.copy()
            quarterly.index = _to_period(quarterly.index, "Q")
            quarterly = quarterly[~quarterly.index.duplicated(keep="last")]
            # Anchor each quarter at its middle month, then interpolate between
            # anchors — the same mid-period convention used everywhere else.
            anchors = pd.Series(
                quarterly.to_numpy(),
                index=pd.PeriodIndex(
                    [p.asfreq("M", how="start") + 1 for p in quarterly.index], freq="M"
                ),
            )
            full = pd.period_range(
                quarterly.index[0].asfreq("M", how="start"),
                quarterly.index[-1].asfreq("M", how="end"),
                freq="M",
            )
            s = anchors.reindex(anchors.index.union(full)).astype(float)
            s = s.interpolate(method="linear", limit_direction="both").reindex(full)
        else:
            s.index = _to_period(s.index, "M")
            s = s[~s.index.duplicated(keep="last")]

        window = s[s.index.astype(str).str.startswith(base_period)]
        if window.empty:
            covered_years = sorted({p.year for p in s.index})
            raise ValueError(
                f"CPI has no observations in base period {base_period!r} "
                f"(covers {s.index[0]}..{s.index[-1]}); cannot rebase. Set "
                f"cpi_base_period in this country's config to a covered year, "
                f"e.g. {covered_years[1] if len(covered_years) > 1 else covered_years[0]}."
            )
        rebased = s / window.mean() * 100.0
        return cls(
            monthly=rebased.rename("cpi"),
            base_period=base_period,
            source_code=source_code,
            source_frequency=freq,
        )

    # -- period averages: for deflating flows -------------------------------

    def period_average(self, freq: str) -> pd.Series:
        """CPI averaged over each period of `freq` — use for flows."""
        grouped = self.monthly.groupby(self.monthly.index.asfreq(freq)).mean()
        return grouped.rename(f"cpi_{freq.lower()}")

    def deflate_flow(self, nominal: pd.Series, freq: str) -> pd.Series:
        """Divide a flow series by the average CPI of its own period."""
        nom = nominal.dropna().astype(float).sort_index()
        periods = _to_period(nom.index, freq)
        cpi = self.period_average(freq).reindex(periods)
        if cpi.isna().any():
            missing = periods[cpi.isna().to_numpy()]
            raise ValueError(
                f"CPI does not cover {len(missing)} period(s) of the nominal series "
                f"(first missing: {missing[0]}). Refusing to deflate a gap."
            )
        real = pd.Series(nom.to_numpy() / cpi.to_numpy() * 100.0, index=nom.index)
        return real.rename(f"{nominal.name or 'value'}_real")

    # -- daily interpolation: for point observations ------------------------

    def daily(self, start: pd.Timestamp | None = None, end: pd.Timestamp | None = None) -> pd.Series:
        """CPI interpolated to daily, anchored at each month's midpoint.

        Monthly CPI is an average over the month, so its natural timestamp is the
        middle of the month, not the first day. Anchoring at the 1st would shift
        every deflated survey record by roughly half a month of inflation — small
        per record, systematic in aggregate.
        """
        mid = self.monthly.copy()
        anchors = pd.DatetimeIndex(
            [p.start_time + (p.end_time - p.start_time) / 2 for p in self.monthly.index]
        )
        mid.index = anchors

        lo = pd.Timestamp(start) if start is not None else anchors[0].normalize()
        hi = pd.Timestamp(end) if end is not None else anchors[-1].normalize()
        span = pd.date_range(min(lo, anchors[0].normalize()), max(hi, anchors[-1].normalize()), freq="D")

        joined = mid.reindex(mid.index.union(span)).interpolate(method="time")
        # Forward only. Beyond the last published month there is nothing to
        # interpolate between, so the last observed level is carried forward —
        # a stated assumption, not an extrapolated trend.
        #
        # Deliberately NOT back-filled. Dates before the CPI begins are left NaN
        # so `deflate_records` refuses them. Back-filling would deflate a record
        # from before coverage by the earliest known price level — treating all
        # the intervening inflation as zero, silently, and returning a number
        # that looks entirely reasonable.
        joined = joined.ffill()
        return joined.reindex(span).rename("cpi_daily")

    def deflate_records(self, values: pd.Series, dates: pd.Series) -> pd.Series:
        """Deflate point observations, each at the CPI of its own date.

        Records dated before the CPI's coverage are refused rather than deflated
        on a stand-in price level.
        """
        d = pd.DatetimeIndex(pd.to_datetime(dates)).normalize()
        table = self.daily(d.min(), d.max())
        factors = table.reindex(d).to_numpy()
        if np.any(~np.isfinite(factors)):
            missing = d[~np.isfinite(factors)]
            raise ValueError(
                f"{len(missing)} observation(s) fall before the CPI's coverage "
                f"(earliest CPI month {self.monthly.index[0]}, earliest such record "
                f"{missing.min().date()}). Refusing to deflate them: there is no price "
                "level for those dates, and substituting the earliest known one would "
                "book the intervening inflation as zero."
            )
        return pd.Series(values.to_numpy(dtype=float) / factors * 100.0, index=values.index)
