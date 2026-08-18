"""Charts for one country's build: what each stage contributed, and where.

The pipeline's whole claim is that four independent channels — quarterly GDP, an
annual anchor, household surveys and official wages — end up on one price basis
and one currency, and can therefore be read against each other. A CSV states that;
a chart is what lets a reviewer *check* it. A survey channel sitting a visible
distance above the Stage 1 backbone is a units error or a definitional mismatch,
and it is obvious in one glance and nearly invisible in a column of numbers.

Two charts per country, because they answer different questions:

* **stage1** — is the deterministic backbone sound? Monthly path against its own
  annual anchor. Nothing modelled, nothing seeded; if these two disagree the
  problem is upstream of every clever thing that follows.
* **nowcast** — did the survey and wage channels earn their place? The harmonised
  series over the Stage 1 backbone, with the extended region shaded and each
  contributing channel drawn on its own axis.

Deliberately plain: no styling beyond what carries meaning, and no colour used as
the only signal. These are read on a laptop by someone deciding whether to trust a
number, not presented.
"""

from __future__ import annotations

import logging
from pathlib import Path

import matplotlib

# Charts are written by a scheduled build with no display attached. Selecting the
# non-interactive backend before pyplot is imported is what keeps that headless.
matplotlib.use("Agg")

import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

log = logging.getLogger(__name__)

# One shared visual grammar so a reviewer reads twelve countries the same way.
_BACKBONE = {"color": "#1f3b57", "linewidth": 1.6, "zorder": 3}
_ANCHOR = {"color": "#c2410c", "marker": "o", "linestyle": "none", "markersize": 4.5, "zorder": 5}
_NOWCAST = {"color": "#0f766e", "linewidth": 2.0, "zorder": 4}
_CHANNEL = {"linewidth": 1.0, "alpha": 0.85, "zorder": 2}
_CHANNEL_COLORS = ("#7c3aed", "#b45309", "#0369a1", "#9d174d", "#4d7c0f")


def _finish(ax, title: str, subtitle: str, currency: str) -> None:
    # Title sits above the subtitle, which sits above the axes. The pad has to
    # clear the subtitle line or the two render on top of each other.
    ax.set_title(title, fontsize=12, loc="left", pad=26)
    if subtitle:
        ax.text(
            0.0, 1.015, subtitle, transform=ax.transAxes,
            fontsize=8.5, color="#475569", va="bottom",
        )
    ax.set_ylabel(f"real GDP per capita ({currency}, annualised)", fontsize=9)
    ax.grid(True, alpha=0.25, linewidth=0.6)
    ax.spines[["top", "right"]].set_visible(False)
    ax.xaxis.set_major_locator(mdates.AutoDateLocator())
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(mdates.AutoDateLocator()))
    ax.tick_params(labelsize=8.5)


def _as_timestamps(series: pd.Series) -> pd.Series:
    """Period-indexed series plot as of their period end, not their label."""
    if isinstance(series.index, pd.PeriodIndex):
        return pd.Series(series.to_numpy(), index=series.index.to_timestamp(how="end"))
    return series


def stage1_chart(
    monthly: pd.Series,
    annual_anchor: pd.Series,
    *,
    iso3: str,
    name: str,
    currency: str,
    path: Path,
) -> Path:
    """The deterministic backbone against its own annual anchor."""
    fig, ax = plt.subplots(figsize=(9, 4.6), dpi=140)
    monthly_t, anchor_t = _as_timestamps(monthly), _as_timestamps(annual_anchor)

    ax.plot(monthly_t.index, monthly_t.to_numpy(), label="Stage 1 monthly path", **_BACKBONE)
    if len(anchor_t):
        ax.plot(anchor_t.index, anchor_t.to_numpy(), label="Annual anchor (observed)", **_ANCHOR)

    _finish(
        ax,
        f"{name} ({iso3}) — Stage 1: deterministic backbone",
        "Quarterly GDP temporally disaggregated to monthly, per capita, deflated by CPI. "
        "No survey or model input.",
        currency,
    )
    ax.legend(frameon=False, fontsize=8.5, loc="best")
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)
    return path


def nowcast_chart(
    nowcast_series: pd.Series,
    source: pd.Series,
    stage1_monthly: pd.Series,
    *,
    channels: dict[str, pd.Series] | None = None,
    iso3: str,
    name: str,
    currency: str,
    path: Path,
) -> Path:
    """The harmonised series over the backbone, with the extended region marked.

    `channels` holds each Stage 2 contribution already bridged onto the Stage 1
    level, so they are directly comparable. Drawing them is the point: a channel
    that diverges is visible here and nowhere else.
    """
    fig, ax = plt.subplots(figsize=(9, 5.0), dpi=140)
    now_t = _as_timestamps(nowcast_series)
    s1_t = _as_timestamps(stage1_monthly)

    ax.plot(
        s1_t.index, s1_t.to_numpy(),
        label="Stage 1 backbone", linestyle="--", **{**_BACKBONE, "linewidth": 1.1},
    )
    for i, (label, series) in enumerate(sorted((channels or {}).items())):
        series_t = _as_timestamps(series.dropna())
        if series_t.empty:
            continue
        ax.plot(
            series_t.index, series_t.to_numpy(),
            label=f"Stage 2: {label}",
            color=_CHANNEL_COLORS[i % len(_CHANNEL_COLORS)],
            **_CHANNEL,
        )
    ax.plot(now_t.index, now_t.to_numpy(), label="Harmonised nowcast", **_NOWCAST)

    # Shade the stretch that exists only because a Stage 2 channel carried it past
    # the national accounts. That region is the entire product; unshaded, the chart
    # would imply the whole line is observed.
    extended = source[source == "nowcast"]
    if len(extended):
        start = _as_timestamps(extended).index[0]
        ax.axvspan(start, now_t.index[-1], color="#0f766e", alpha=0.07, zorder=0)
        ax.axvline(start, color="#0f766e", linewidth=0.9, alpha=0.5, zorder=1)
        ax.text(
            start, ax.get_ylim()[1], "  nowcast extension",
            fontsize=8, color="#0f766e", va="top", ha="left",
        )
        subtitle = f"Extended past the national accounts from {start.date()}."
    else:
        subtitle = "Stage 1 only — no survey or wage channel was usable, so nothing extends it."

    _finish(ax, f"{name} ({iso3}) — harmonised nowcast", subtitle, currency)
    ax.legend(frameon=False, fontsize=8.5, loc="best")
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)
    return path


def fleet_coverage_chart(rows: list[dict], *, path: Path) -> Path | None:
    """How far each country's series runs, and how much of that is nowcast.

    The fleet's honest summary: a country whose bar shows no extension is Stage 1
    only, and seeing thirty of those at once says more about survey coverage than
    any table.
    """
    usable = [r for r in rows if r.get("last_date")]
    if not usable:
        return None

    usable.sort(key=lambda r: str(r.get("last_date")), reverse=True)
    labels = [r["iso3"] for r in usable]
    ends = [pd.Timestamp(r["last_date"]) for r in usable]
    starts = [
        pd.Timestamp(r["nowcast_from"]) if r.get("nowcast_from") else None for r in usable
    ]

    fig, ax = plt.subplots(figsize=(9, max(4.0, 0.24 * len(usable))), dpi=140)
    for i, (end, start) in enumerate(zip(ends, starts)):
        ax.plot([end, end], [i - 0.3, i + 0.3], color="#1f3b57", linewidth=2.0)
        if start is not None:
            ax.plot([start, end], [i, i], color="#0f766e", linewidth=3.0, alpha=0.85)
            ax.plot([start, start], [i - 0.2, i + 0.2], color="#0f766e", linewidth=1.2)

    ax.set_yticks(range(len(labels)))
    ax.set_yticklabels(labels, fontsize=7.5)
    ax.invert_yaxis()
    ax.set_title(
        "Fleet coverage — series end, and the stretch carried by Stage 2",
        fontsize=12, loc="left", pad=14,
    )
    ax.text(
        0.0, 1.02,
        "Teal = extended past the national accounts by a survey or wage channel. "
        "A bare tick = Stage 1 only.",
        transform=ax.transAxes, fontsize=8.5, color="#475569", va="bottom",
    )
    ax.grid(True, axis="x", alpha=0.25, linewidth=0.6)
    ax.spines[["top", "right", "left"]].set_visible(False)
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(mdates.AutoDateLocator()))
    ax.tick_params(axis="x", labelsize=8.5)
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)
    return path
