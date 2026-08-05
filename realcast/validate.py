"""Validation that runs on every series before it is used.

The checks in `guards.py` assert *identities* — things that must hold or the
arithmetic is meaningless. These are different: they are **plausibility** checks,
which cannot prove anything and are not supposed to. Their job is to notice that a
number is strange and say so, because the alternative is that a decimal-point
error or a currency redenomination flows through a mathematically flawless
pipeline and out into the panel looking like economics.

Findings are **structured and non-fatal by default**. A hard failure on an
implausible-but-real value (Argentina's inflation, a redenomination, a war) would
delete a country that genuinely belongs in the panel. So the default is to record
and surface, and only the checks that indicate a definite defect — a level break
consistent with a units change — escalate.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from typing import Literal

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)

Severity = Literal["info", "warning", "error"]


@dataclass
class Finding:
    check: str
    severity: Severity
    series: str
    message: str
    at: str = ""
    value: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Report:
    """Collected findings. Stored in full, logged in summary.

    Every finding goes into provenance so it is inspectable after the fact, but the
    log gets an aggregate. Enumerating each one seems more transparent and is the
    opposite: Brazil's inflation history alone produces 113 legitimate warnings, so
    a 40-country fleet would emit thousands of lines and bury anything that
    actually needs attention.
    """

    findings: list[Finding] = field(default_factory=list)

    def add(self, finding: Finding) -> None:
        self.findings.append(finding)

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "error"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict:
        return {
            "checks_run": len({f.check for f in self.findings}) if self.findings else 0,
            "findings": [f.to_dict() for f in self.findings],
            "counts": {
                s: sum(1 for f in self.findings if f.severity == s)
                for s in ("info", "warning", "error")
            },
        }

    def raise_if_errors(self, context: str) -> None:
        if self.errors:
            joined = "; ".join(f.message for f in self.errors)
            raise ValueError(f"{context}: {joined}")

    def log_summary(self, context: str) -> None:
        """One line per (series, check, severity), plus every error in full.

        Errors are enumerated because there are few of them by construction and
        each indicates a probable defect. Warnings are counted, with the worst
        example named so the summary is actionable rather than just a tally.
        """
        if not self.findings:
            log.info("%s: validation clean", context)
            return

        grouped: dict[tuple[str, str, str], list[Finding]] = {}
        for finding in self.findings:
            grouped.setdefault((finding.series, finding.check, finding.severity), []).append(
                finding
            )

        for (series_name, check, severity), items in sorted(grouped.items()):
            if severity == "error":
                for item in items:
                    log.error("[%s] %s: %s", check, series_name, item.message)
                continue
            worst = max(items, key=lambda f: abs(f.value or 0.0))
            log.info(
                "[%s] %s: %d %s finding(s); largest %s",
                check,
                series_name,
                len(items),
                severity,
                worst.at or "n/a",
            )


# --------------------------------------------------------------------------
# Individual checks
# --------------------------------------------------------------------------

def check_year_over_year(
    series: pd.Series,
    *,
    name: str,
    periods_per_year: int,
    warn_log_change: float = 0.30,
    error_log_change: float = 1.50,
) -> Report:
    """Flag implausible year-over-year moves.

    Thresholds are on the **log** change, so they are symmetric: a halving and a
    doubling are equally far from no change, which a percentage threshold gets
    wrong (a -50% move and a +100% move are the same size).

    A large move alone does not indicate a defect, and treating it as one is a
    mistake this check originally made: it labelled Brazil's 1988–95 hyperinflation
    a probable units error 88 times over. 2,614% inflation in 1990 is historically
    accurate.

    What separates the two is **isolation**, not magnitude:

    * A **units change or redenomination** is a single discontinuity. One period
      jumps, and the series then continues at the new level, so the huge change has
      ordinary neighbours. That is a defect → ``error``.
    * **Hyperinflation** is a regime. Huge changes arrive in a sustained run of
      consecutive periods. That is economics → ``warning``, reported with the span
      so a reviewer can see what it is.
    """
    report = Report()
    clean = series.dropna()
    if len(clean) <= periods_per_year:
        report.add(
            Finding(
                check="year_over_year",
                severity="info",
                series=name,
                message=f"only {len(clean)} observations; fewer than one year, check skipped",
            )
        )
        return report

    if (clean <= 0).any():
        return report  # log change is undefined; positivity is guards.py's job

    change = np.log(clean).diff(periods_per_year).dropna()
    extreme = change.abs() >= error_log_change
    elevated = change.abs() >= warn_log_change

    # A regime is a run of consecutive elevated periods. `periods_per_year` is the
    # natural neighbourhood: for monthly data, a genuine units error affects one
    # month's worth of year-on-year comparisons, not a whole year of them.
    span = max(2, periods_per_year)
    neighbours_elevated = (
        elevated.rolling(span * 2 + 1, center=True, min_periods=1).sum() - elevated.astype(int)
    )

    regime_periods = [
        stamp for stamp in change.index if extreme[stamp] and neighbours_elevated[stamp] >= span
    ]
    if regime_periods:
        worst = change.reindex(regime_periods).abs().idxmax()
        report.add(
            Finding(
                check="year_over_year",
                severity="warning",
                series=name,
                at=str(worst),
                value=float(change[worst]),
                message=(
                    f"sustained extreme inflation/growth regime across {len(regime_periods)} "
                    f"period(s), {regime_periods[0]}..{regime_periods[-1]}, peaking at "
                    f"{np.expm1(change[worst]) * 100:+,.0f}% ({worst}). Reported as economics, "
                    f"not a defect: a units error is an isolated discontinuity, whereas this is "
                    f"a run of consecutive periods."
                ),
            )
        )

    for stamp, value in change.items():
        if extreme[stamp] and stamp not in set(regime_periods):
            report.add(
                Finding(
                    check="year_over_year",
                    severity="error",
                    series=name,
                    at=str(stamp),
                    value=float(value),
                    message=(
                        f"isolated year-over-year change of {np.expm1(value) * 100:+,.0f}% at "
                        f"{stamp} (log {value:+.2f}) with ordinary neighbouring periods. An "
                        f"isolated discontinuity of this size is a units change or a currency "
                        f"redenomination, not growth."
                    ),
                )
            )
        elif elevated[stamp] and not extreme[stamp]:
            report.add(
                Finding(
                    check="year_over_year",
                    severity="warning",
                    series=name,
                    at=str(stamp),
                    value=float(value),
                    message=(
                        f"large year-over-year change of {np.expm1(value) * 100:+,.1f}% at {stamp}"
                    ),
                )
            )
    return report


def check_level_break(
    series: pd.Series,
    *,
    name: str,
    window: int = 12,
    sigma: float = 8.0,
) -> Report:
    """Flag a single-period jump far outside the series' own recent volatility.

    Uses a **trailing** window, so the comparison only ever uses data available
    before the jump. A centred window would let the jump inflate its own reference
    volatility and hide itself.
    """
    report = Report()
    clean = series.dropna()
    if len(clean) < window + 2 or (clean <= 0).any():
        return report

    step = np.log(clean).diff().dropna()
    trailing_sd = step.rolling(window, min_periods=window).std().shift(1)
    trailing_mean = step.rolling(window, min_periods=window).mean().shift(1)

    for stamp in step.index:
        sd, mean = trailing_sd.get(stamp), trailing_mean.get(stamp)
        if sd is None or not np.isfinite(sd) or sd <= 0:
            continue
        z = (step[stamp] - mean) / sd
        if abs(z) >= sigma:
            report.add(
                Finding(
                    check="level_break",
                    severity="warning",
                    series=name,
                    at=str(stamp),
                    value=float(z),
                    message=(
                        f"single-period move of {z:+.1f} trailing sd at {stamp} — "
                        f"a break relative to this series' own recent volatility"
                    ),
                )
            )
    return report


def check_range(
    series: pd.Series,
    *,
    name: str,
    minimum: float | None = None,
    maximum: float | None = None,
) -> Report:
    """Flag values outside a declared plausible range."""
    report = Report()
    clean = series.dropna()
    for label, bound, comparison in (
        ("below", minimum, lambda v, b: v < b),
        ("above", maximum, lambda v, b: v > b),
    ):
        if bound is None:
            continue
        bad = clean[[comparison(v, bound) for v in clean]]
        if len(bad):
            report.add(
                Finding(
                    check="range",
                    severity="warning",
                    series=name,
                    at=str(bad.index[0]),
                    value=float(bad.iloc[0]),
                    message=(
                        f"{len(bad)} value(s) {label} the plausible bound {bound:,.0f}; "
                        f"first {bad.iloc[0]:,.2f} at {bad.index[0]}"
                    ),
                )
            )
    return report


def check_gaps(series: pd.Series, *, name: str, freq: str) -> Report:
    """Flag interior gaps — periods missing inside the series' own span.

    A gap at the *edge* is a publication lag. A gap in the *middle* means a period
    the agency published was dropped somewhere in the fetch or parse, and it will
    quietly distort any period average computed over it.
    """
    report = Report()
    clean = series.dropna()
    if len(clean) < 3 or not isinstance(clean.index, pd.PeriodIndex):
        return report
    # The config spells annual "A"; pandas has moved to "Y" and warns on the old
    # alias. Normalise here rather than letting a deprecation warning surface on
    # every annual series in every run.
    expected = pd.period_range(
        clean.index[0], clean.index[-1], freq=_PANDAS_FREQ_ALIAS.get(freq.upper(), freq)
    )
    missing = expected.difference(clean.index)
    if len(missing):
        report.add(
            Finding(
                check="interior_gap",
                severity="warning",
                series=name,
                at=str(missing[0]),
                message=(
                    f"{len(missing)} period(s) missing inside the series span "
                    f"(first {missing[0]}, last {missing[-1]})"
                ),
            )
        )
    return report


# --------------------------------------------------------------------------
# Cross-source conflict
# --------------------------------------------------------------------------

@dataclass
class Conflict:
    """A disagreement between two independent sources for the same channel.

    Both sources are recorded. Neither is discarded and they are never averaged:
    an average matches neither agency's published figure and cannot be reconciled
    with either, which turns a visible disagreement into an invisible one.
    """

    channel: str
    primary_code: str
    secondary_code: str
    overlap: int
    median_abs_log_gap: float
    max_abs_log_gap: float
    worst_at: str
    correlation: float
    verdict: str
    primary_last: str = ""
    secondary_last: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def compare_sources(
    primary: pd.Series,
    secondary: pd.Series,
    *,
    channel: str,
    primary_code: str,
    secondary_code: str,
    tolerance: float = 0.02,
) -> Conflict:
    """Compare two sources for one channel over their common periods.

    Compared in logs so the gap is scale-free and reads as a percentage. Both
    series must already be on the same basis — same units, same deflator — which
    is the caller's job and is why `cross_checks` runs after normalisation.
    """
    a, b = primary.dropna().astype(float), secondary.dropna().astype(float)
    joined = pd.concat([a.rename("primary"), b.rename("secondary")], axis=1, join="inner").dropna()
    joined = joined[(joined["primary"] > 0) & (joined["secondary"] > 0)]

    if joined.empty:
        return Conflict(
            channel=channel,
            primary_code=primary_code,
            secondary_code=secondary_code,
            overlap=0,
            median_abs_log_gap=float("nan"),
            max_abs_log_gap=float("nan"),
            worst_at="",
            correlation=float("nan"),
            verdict="no overlapping periods — the two sources cannot be compared",
            primary_last=str(a.index[-1]) if len(a) else "",
            secondary_last=str(b.index[-1]) if len(b) else "",
        )

    gap = np.log(joined["primary"]) - np.log(joined["secondary"])
    median_gap, max_gap = float(gap.abs().median()), float(gap.abs().max())
    worst_at = str(gap.abs().idxmax())
    correlation = (
        float(np.corrcoef(np.log(joined["primary"]), np.log(joined["secondary"]))[0, 1])
        if len(joined) > 2
        else float("nan")
    )

    if median_gap <= tolerance:
        verdict = f"agree within {tolerance:.0%} (median gap {median_gap:.2%})"
    elif correlation > 0.98:
        # Same shape, different level: almost always a vintage or base difference
        # rather than a measurement disagreement. Worth knowing, not alarming.
        verdict = (
            f"CONFLICT: level differs by a median {median_gap:.1%} but shapes track "
            f"(r={correlation:.4f}) — likely a different vintage or base year, not a "
            f"different measurement. Primary retained."
        )
    else:
        verdict = (
            f"CONFLICT: median gap {median_gap:.1%}, worst {max_gap:.1%} at {worst_at}, "
            f"correlation {correlation:.3f}. The sources disagree on shape as well as "
            f"level — resolve against the agencies' definitions. Primary retained."
        )

    return Conflict(
        channel=channel,
        primary_code=primary_code,
        secondary_code=secondary_code,
        overlap=int(len(joined)),
        median_abs_log_gap=median_gap,
        max_abs_log_gap=max_gap,
        worst_at=worst_at,
        correlation=correlation,
        verdict=verdict,
        primary_last=str(a.index[-1]),
        secondary_last=str(b.index[-1]),
    )


# --------------------------------------------------------------------------
# Bundled validation for a fetched series
# --------------------------------------------------------------------------

_PERIODS_PER_YEAR = {"Y": 1, "A": 1, "Q": 4, "M": 12, "D": 365}
_PANDAS_FREQ_ALIAS = {"A": "Y"}


def validate_series(
    series: pd.Series,
    *,
    name: str,
    freq: str,
    minimum: float | None = None,
    maximum: float | None = None,
) -> Report:
    """Run every applicable check on one fetched series."""
    report = Report()
    per_year = _PERIODS_PER_YEAR.get(freq.upper()[0], 1)

    for sub in (
        check_year_over_year(series, name=name, periods_per_year=per_year),
        check_level_break(series, name=name, window=min(12, max(4, per_year * 2))),
        check_range(series, name=name, minimum=minimum, maximum=maximum),
        check_gaps(series, name=name, freq=freq),
    ):
        report.findings.extend(sub.findings)

    return report
