"""Stage 2 — the survey channel, anchored to Stage 1.

Per survey: discover what the publisher currently serves → parse only the needed
columns → assign an observation date to every record → deflate each record by the
CPI *at that date* → aggregate in variable trailing windows, raking each window to
the pooled demographic composition → deseasonalise → bridge onto Stage 1.

**The survey supplies short-term variation only, never the level.** Its level and
trend come from Stage 1, which rests on national accounts. This is the important
architectural commitment: a household survey's absolute level reflects its own
frame, its own income concept, and its own non-response, none of which are
comparable to national accounts. What the survey *does* know — and Stage 1 cannot
— is what happened in the last few weeks. So the bridge maps the survey onto
Stage 1's scale, and `harmonise` uses only its deviation from Stage 1's trend.

Every survey the country publishes is used. More surveys means more coverage of a
sparse timeline, and each is bridged independently rather than pooled: a monthly
labour-force survey and a continuous household survey measure different things,
and averaging them before bridging would blur both.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from realcast.econ.deflate import Deflator
from realcast.econ.deseason import deseasonalise
from realcast.guards import PriceBasis, assert_no_future_leak, assert_same_price_basis
from realcast.schemas import CountryConfig, SurveySpec
from realcast.sources import discover as discovery
from realcast.survey import (
    Bridge,
    aggregate,
    assign_dates,
    fit_bridge,
    implied_frequency,
    load as load_survey,
    needed_columns,
    sparsity_report,
)

log = logging.getLogger(__name__)


@dataclass
class SurveyResult:
    """One survey's contribution, and whether it earned its place."""

    name: str
    series: pd.Series
    bridged: pd.Series | None
    bridge: Bridge | None
    frequency: str
    diagnostics: pd.DataFrame = field(default_factory=pd.DataFrame)
    provenance: dict = field(default_factory=dict)

    @property
    def usable(self) -> bool:
        return self.bridged is not None and not self.bridged.empty


@dataclass
class Stage2Result:
    surveys: list[SurveyResult] = field(default_factory=list)
    provenance: dict = field(default_factory=dict)

    @property
    def usable(self) -> list[SurveyResult]:
        return [s for s in self.surveys if s.usable]


def build(
    config: CountryConfig,
    stage1_daily: pd.Series,
    price_basis: PriceBasis,
    deflator: Deflator,
    *,
    as_of: pd.Timestamp | None = None,
    refresh: bool = False,
) -> Stage2Result:
    """Build every configured survey for one country."""
    as_of = pd.Timestamp(as_of or pd.Timestamp.utcnow().tz_localize(None)).normalize()

    # Stage 2 must be deflated by the *same* CPI Stage 1 was. Checking the basis
    # against itself looks redundant; it is not — it catches a Stage 2 run against
    # a cached Stage 1 built before a CPI revision, which is otherwise invisible.
    own_basis = PriceBasis.of(deflator, config.currency)
    assert_same_price_basis(
        price_basis, own_basis, context=f"{config.iso3} Stage 1 vs Stage 2"
    )

    results: list[SurveyResult] = []
    for spec in config.surveys:
        try:
            results.append(
                _build_one(spec, config, stage1_daily, deflator, as_of=as_of, refresh=refresh)
            )
        except Exception as exc:  # noqa: BLE001
            # One broken survey must not lose the others, or the country.
            log.warning("%s: survey %r failed (%s)", config.iso3, spec.name, exc)
            results.append(
                SurveyResult(
                    name=spec.name,
                    series=pd.Series(dtype=float),
                    bridged=None,
                    bridge=None,
                    frequency=implied_frequency(spec),
                    provenance={"status": "failed", "error": f"{type(exc).__name__}: {exc}"},
                )
            )

    return Stage2Result(
        surveys=results,
        provenance={
            "surveys_configured": len(config.surveys),
            "surveys_usable": sum(1 for r in results if r.usable),
            "price_basis": own_basis.to_dict(),
        },
    )


def _build_one(
    spec: SurveySpec,
    config: CountryConfig,
    stage1_daily: pd.Series,
    deflator: Deflator,
    *,
    as_of: pd.Timestamp,
    refresh: bool,
) -> SurveyResult:
    frame, files = _read_all_periods(spec, refresh=refresh)
    if frame.empty:
        raise ValueError(f"survey {spec.name!r} parsed to zero records")

    # -- date every record, then deflate at its own date -------------------
    frame["observed_on"] = assign_dates(frame, spec)
    frame = frame.dropna(subset=["observed_on"])
    frame = frame[frame["observed_on"] <= as_of]
    if frame.empty:
        raise ValueError(f"survey {spec.name!r} has no records dated on or before {as_of.date()}")

    values = pd.to_numeric(frame[spec.value_column], errors="coerce")
    frame["real_value"] = deflator.deflate_records(values, frame["observed_on"])
    frame["weight"] = (
        pd.to_numeric(frame[spec.weight_column], errors="coerce")
        if spec.weight_column in frame.columns
        else 1.0
    )

    # -- variable-window aggregation with demographic raking ---------------
    frequency = implied_frequency(spec)
    series, diagnostics = aggregate(
        frame,
        demographic_columns=spec.demographic_columns,
        frequency=frequency,
    )
    if series.empty:
        raise ValueError(
            f"survey {spec.name!r}: no window reached the minimum effective sample size"
        )

    adjusted = deseasonalise(series, period={"D": 7, "M": 12, "Q": 4}.get(frequency)).dropna()
    assert_no_future_leak(adjusted, as_of, context=f"{config.iso3} survey {spec.name}")

    # -- bridge onto Stage 1 ----------------------------------------------
    bridge = fit_bridge(adjusted, stage1_daily)
    bridged = bridge.apply(adjusted) if bridge.accepted else None

    provenance = {
        "status": "built" if bridge.accepted else "bridge_rejected",
        # The definitional fingerprint. Without it "household income" does not say
        # whether the figure is a mean or a median, gross or net, per household or
        # equivalized — and those differ by 20-30% in most income distributions.
        "definition": spec.definition,
        "frequency": frequency,
        "access_tier": spec.access_tier,
        "periods_parsed": len(files),
        "records": int(len(frame)),
        "raking_dimensions": spec.demographic_columns,
        "bridge": bridge.verdict,
        "bridge_slope": bridge.slope,
        "bridge_r_squared": bridge.r_squared,
        "bridge_overlap": bridge.overlap,
        "deflated_at": "per-record CPI on the assigned observation date",
        **{f"sparsity_{k}": v for k, v in sparsity_report(diagnostics).items()},
    }
    if spec.date_assignment.value == "interview_month":
        provenance["avg_interview_day"] = spec.avg_interview_day

    return SurveyResult(
        name=spec.name,
        series=series,
        bridged=bridged,
        bridge=bridge,
        frequency=frequency,
        diagnostics=diagnostics,
        provenance=provenance,
    )


def _remote_periods(spec: SurveySpec, *, refresh: bool) -> list[discovery.DiscoveredFile]:
    """Which periods the publisher currently serves, by whichever route it allows.

    Enumeration first: a listing reports periods and renamings a template cannot
    anticipate. A template is the fallback for publishers that serve files but no
    index, and it is probe-verified rather than assumed — see
    `realcast.sources.discover`.
    """
    if spec.index_url and spec.file_pattern:
        if spec.subdir_pattern:
            return discovery.discover_nested(
                spec.index_url, spec.subdir_pattern, spec.file_pattern, refresh=refresh
            )
        return discovery.discover(spec.index_url, spec.file_pattern, refresh=refresh)
    if spec.url_template:
        return discovery.discover_template(
            spec.url_template, spec.period_start, spec.period_end, refresh=refresh
        )
    return []


def _budgeted_periods(
    found: list[discovery.DiscoveredFile],
    spec: SurveySpec,
    *,
    refresh: bool,
) -> list[discovery.DiscoveredFile]:
    """Bound how many *new* archives one country downloads in a single run.

    Everything already cached is kept — the cap costs nothing once a country is
    warm. Of what remains, the newest are taken first, because those are the
    periods that extend the series; older ones only sharpen the bridge fit and can
    arrive on the next run.

    The alternative is what Brazil did: 57 uncached PNADC archives at roughly
    twenty minutes each, eleven hours in which the rest of the fleet waits for a
    survey it does not need.
    """
    from realcast.config import settings
    from realcast.sources.cache import is_cached

    budget = settings().survey_max_new_periods
    if budget <= 0 or refresh:
        return found

    cached = [f for f in found if is_cached(f.url)]
    fresh = [f for f in found if not is_cached(f.url)]
    if len(fresh) <= budget:
        return found

    taken = sorted(fresh, key=lambda f: f.period)[-budget:]
    deferred = len(fresh) - len(taken)
    log.warning(
        "survey %r: %d uncached period(s) exceed the per-run budget of %d; taking the "
        "%d newest and deferring %d to the next run (set REALCAST_SURVEY_MAX_NEW_PERIODS "
        "to change). The series will be short until the backfill completes.",
        spec.name, len(fresh), budget, len(taken), deferred,
    )
    return sorted(cached + taken, key=lambda f: f.period)


def _read_all_periods(spec: SurveySpec, *, refresh: bool) -> tuple[pd.DataFrame, list[str]]:
    """Gather every available period of one survey.

    Remote periods are never assumed: either a directory listed them, or every
    constructed URL was probed and proved to be a file. See
    `realcast.sources.discover` for why that distinction is load-bearing.
    """
    from realcast.config import settings
    from realcast.sources.cache import fetch_bytes

    paths: list[Path] = []
    labels: list[str] = []

    for found in _budgeted_periods(_remote_periods(spec, refresh=refresh), spec, refresh=refresh):
        paths.append(fetch_bytes(found.url, refresh=refresh))
        labels.append(found.cache_key)

    if spec.local_dir:
        root = Path(spec.local_dir)
        if not root.is_absolute():
            root = settings().data_dir / spec.local_dir
        if root.exists():
            for path in sorted(root.rglob("*")):
                if path.is_file() and path.stat().st_size > 0:
                    paths.append(path)
                    labels.append(path.name)
        elif not paths:
            raise FileNotFoundError(
                f"survey {spec.name!r} expects microdata at {root}, which does not exist. "
                f"Access tier is {spec.access_tier!r}"
                + (
                    " — this source needs a one-off manual download; see its source_url."
                    if spec.access_tier == "manual"
                    else "."
                )
            )

    if not paths:
        if not (spec.index_url or spec.url_template or spec.local_dir):
            raise FileNotFoundError(
                f"survey {spec.name!r} declares no way to reach its files. Set index_url + "
                "file_pattern (preferred, when the publisher serves a listing), or "
                "url_template + period_start/period_end (when it serves files but no "
                "listing anywhere), or local_dir (manual-tier data staged by hand)."
            )
        raise FileNotFoundError(f"survey {spec.name!r} resolved to no files")

    wanted = needed_columns(spec)
    frames = []
    for path in paths:
        try:
            frames.append(load_survey(path, spec, columns=wanted))
        except Exception as exc:  # noqa: BLE001
            log.warning("survey %r: could not read %s (%s)", spec.name, path.name, exc)

    if not frames:
        raise ValueError(f"survey {spec.name!r}: every file failed to parse")
    return pd.concat(frames, ignore_index=True), labels
