"""End-to-end orchestration: one country, or all forty.

`run_country` is the whole build for one economy — Stage 1, Stage 2, harmonise,
write artefacts. `run_fleet` walks the 40 and assembles one panel.

**One country's failure never takes down the fleet.** A statistics office
reshuffling a URL is routine; it must degrade to "39 built, 1 reported as failed
with a reason" and not to an empty panel. Equally, a country that fails is
recorded as failed — it does not silently vanish from a panel that then looks
complete.
"""

from __future__ import annotations

import logging
import subprocess
import traceback
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from realcast import catalog as survey_catalog
from realcast import harmonise as harmoniser
from realcast import panel as panel_schema
from realcast import stage1 as stage1_builder
from realcast import stage2 as stage2_builder
from realcast import store
from realcast.config import COUNTRY_CONFIG_DIR, settings
from realcast.economies import ECONOMIES
from realcast.provenance import FETCH_LOG
from realcast.runstate import CountryState, RunState, config_digest
from realcast.schemas import CountryConfig

log = logging.getLogger(__name__)


@dataclass
class CountryRun:
    iso3: str
    ok: bool
    nowcast: harmoniser.Nowcast | None = None
    error: str | None = None
    provenance: dict = field(default_factory=dict)
    # "Not researched yet" and "researched, but the build broke" call for entirely
    # different follow-ups. Collapsing them into one count means a real regression
    # hides among the not-yet-configured majority.
    configured: bool = True


def config_path(iso3: str) -> Path:
    return COUNTRY_CONFIG_DIR / f"{iso3.lower()}.yaml"


def available_configs() -> list[str]:
    return sorted(p.stem.upper() for p in COUNTRY_CONFIG_DIR.glob("*.yaml"))


def run_country(
    iso3: str,
    *,
    as_of: pd.Timestamp | None = None,
    refresh: bool = False,
    write: bool = True,
) -> CountryRun:
    """Build one country end to end."""
    as_of = pd.Timestamp(as_of or pd.Timestamp.utcnow().tz_localize(None)).normalize()
    path = config_path(iso3)
    if not path.exists():
        return CountryRun(
            iso3=iso3.upper(),
            ok=False,
            configured=False,
            error=(
                f"no config yet. Run `realcast research --iso3 {iso3.upper()}` to draft one, "
                "then review it before committing."
            ),
        )

    try:
        config = CountryConfig.load(path)
        log.info("[%s] building Stage 1", config.iso3)
        s1 = stage1_builder.build(config, as_of=as_of, refresh=refresh)

        log.info("[%s] building Stage 2 (%d survey(s) configured)", config.iso3, len(config.surveys))
        s2 = stage2_builder.build(
            config, s1.daily, s1.price_basis, s1.deflator, as_of=as_of, refresh=refresh
        )

        log.info("[%s] harmonising", config.iso3)
        nowcast = harmoniser.harmonise(s1, s2, as_of=as_of)

        provenance = {
            "iso3": config.iso3,
            "name": config.name,
            "currency": config.currency,
            "as_of": str(as_of.date()),
            "commit": _git_commit(),
            "stage1": s1.provenance,
            "stage2": s2.provenance,
            "surveys": [r.provenance | {"name": r.name} for r in s2.surveys],
            "harmonise": nowcast.provenance,
            "channels_used": nowcast.channels_used,
            "channels_rejected": nowcast.channels_rejected,
        }

        if write:
            _write_country(config, nowcast, s1, s2, provenance)

        return CountryRun(iso3=config.iso3, ok=True, nowcast=nowcast, provenance=provenance)

    except Exception as exc:  # noqa: BLE001
        log.error("[%s] failed: %s", iso3.upper(), exc)
        log.debug("%s", traceback.format_exc())
        return CountryRun(
            iso3=iso3.upper(),
            ok=False,
            error=f"{type(exc).__name__}: {exc}",
            provenance={"traceback": traceback.format_exc()},
        )


def _write_country(
    config: CountryConfig,
    nowcast: harmoniser.Nowcast,
    s1: stage1_builder.Stage1Result,
    s2: stage2_builder.Stage2Result,
    provenance: dict,
) -> None:
    iso3 = config.iso3
    out = settings().output_dir / iso3
    out.mkdir(parents=True, exist_ok=True)

    nowcast.to_frame().to_csv(out / f"nowcast_{iso3}.csv", index_label="date")
    s1.monthly.to_frame("real_gdp_pc_lcu").to_csv(out / f"stage1_monthly_{iso3}.csv", index_label="date")
    s1.annual_anchor.to_frame("real_gdp_pc_lcu").to_csv(
        out / f"anchor_annual_{iso3}.csv", index_label="period"
    )
    for result in s2.surveys:
        if not result.diagnostics.empty:
            result.diagnostics.to_csv(out / f"survey_{iso3}_{_slug(result.name)}.csv", index_label="date")
    store.write_json(out / f"provenance_{iso3}.json", provenance)

    # What surveys this country has and which need a person. Written for every
    # country, including those with nothing configured — that is exactly the case
    # a reader needs, and an absent file would read as "no surveys exist".
    (out / f"surveys_{iso3}.md").write_text(
        survey_catalog.render_country(config), encoding="utf-8"
    )

    _write_charts(config, nowcast, s1, s2, out)


def _write_charts(
    config: CountryConfig,
    nowcast: harmoniser.Nowcast,
    s1: stage1_builder.Stage1Result,
    s2: stage2_builder.Stage2Result,
    out: Path,
) -> None:
    """Render the two per-country charts.

    Isolated and non-fatal: a chart is a reading aid, and a country whose numbers
    built correctly must not be reported as failed because a renderer tripped. The
    failure is logged rather than swallowed silently.
    """
    from realcast import charts

    # Each usable survey, bridged onto the Stage 1 level so the lines are directly
    # comparable. `bridged` is the post-bridge series; the raw one is on a different
    # level and drawing it would invite exactly the wrong comparison.
    channels = {
        result.name: result.bridged
        for result in s2.surveys
        if result.usable and result.bridged is not None and not result.bridged.empty
    }
    try:
        charts.stage1_chart(
            s1.monthly, s1.annual_anchor,
            iso3=config.iso3, name=config.name, currency=config.currency,
            path=out / f"chart_stage1_{config.iso3}.png",
        )
        charts.nowcast_chart(
            nowcast.series, nowcast.source, s1.monthly,
            channels=channels,
            iso3=config.iso3, name=config.name, currency=config.currency,
            path=out / f"chart_nowcast_{config.iso3}.png",
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("[%s] charts not rendered: %s: %s", config.iso3, type(exc).__name__, exc)


def run_fleet(
    *,
    only: list[str] | None = None,
    as_of: pd.Timestamp | None = None,
    refresh: bool = False,
    restart: bool = False,
) -> tuple[pd.DataFrame, dict]:
    """Build every configured economy and assemble one panel.

    Resumable: a country that already built successfully for this `as_of` and this
    exact config is skipped. Pass `restart=True` to force a full rebuild.
    """
    as_of = pd.Timestamp(as_of or pd.Timestamp.utcnow().tz_localize(None)).normalize()
    targets = [e.iso3 for e in ECONOMIES if not only or e.iso3 in {o.upper() for o in only}]
    FETCH_LOG.reset()

    # Restore the parse cache and checkpoint before the first fetch, or every run
    # starts cold and every crash costs the whole fleet.
    if settings().s3_state:
        store.sync_down(f"{settings().s3_state.rstrip('/')}/cache", settings().cache_dir)

    state = RunState(settings().cache_dir / "runstate.json", as_of)
    if restart:
        # Scoped to the requested subset, so rebuilding one country does not
        # discard the checkpoints of the rest of the fleet.
        state.clear(only=targets if only else None)

    runs: list[CountryRun] = []
    resumed: list[str] = []
    for iso3 in targets:
        digest = config_digest(config_path(iso3))
        previous = state.should_skip(iso3, digest)
        if previous is not None:
            log.info("[%s] already built for as_of=%s; skipping", iso3, state.as_of)
            resumed.append(iso3)
            continue

        run = run_country(iso3, as_of=as_of, refresh=refresh)
        runs.append(run)
        state.record(
            CountryState(
                iso3=run.iso3,
                status="built" if run.ok else ("not_configured" if not run.configured else "failed"),
                config_digest=digest,
                rows=int(len(run.nowcast.series)) if run.nowcast is not None else 0,
                last_date=(
                    str(run.nowcast.series.index[-1].date()) if run.nowcast is not None else ""
                ),
                channels_used=run.nowcast.channels_used if run.nowcast is not None else [],
                error=run.error,
            )
        )

    # Countries skipped this pass still belong in the panel, so their per-country
    # artefacts are re-read from disk rather than rebuilt.
    blocks: list[pd.DataFrame] = []
    for run in [r for r in runs if r.ok and r.nowcast is not None]:
        assert run.nowcast is not None
        frame = run.nowcast.to_frame().reset_index(names="date")
        frame.insert(0, "iso3", run.iso3)
        frame["currency"] = run.provenance.get("currency", "")
        basis = run.provenance.get("stage1", {}).get("price_basis", {})
        frame["cpi_base_period"] = basis.get("base_period", "")
        frame["cpi_fingerprint"] = basis.get("fingerprint", "")
        blocks.append(frame)
    # Countries outside this pass's scope — skipped by the checkpoint, or excluded
    # by `--only` — are re-read from their artefacts so the published panel stays
    # the union of everything built. Otherwise a targeted rebuild silently
    # truncates the panel to whatever was in scope, which looks exactly like the
    # rest of the fleet having failed.
    in_scope = {r.iso3 for r in runs}
    carry_forward = [
        iso3
        for iso3 in available_configs()
        if iso3 not in in_scope and (iso3 in resumed or only)
    ]
    for iso3 in carry_forward:
        recovered = _read_country_artefacts(iso3)
        if recovered is not None:
            blocks.append(recovered)
            if iso3 not in resumed:
                log.info("[%s] outside this pass; carried forward from its last build", iso3)
        elif iso3 in resumed:
            log.warning("[%s] checkpointed as built but its artefacts are missing", iso3)

    built_iso3 = sorted({b["iso3"].iloc[0] for b in blocks}) if blocks else []
    panel = (
        pd.concat(blocks, ignore_index=True).sort_values(["iso3", "date"])
        if blocks
        else panel_schema.empty_panel()
    )

    built = [r for r in runs if r.ok and r.nowcast is not None]
    broken = [r for r in runs if not r.ok and r.configured]
    unconfigured = [r.iso3 for r in runs if not r.configured]

    out = settings().output_dir
    panel_path = out / "panel_all_countries.csv"
    # Coerce, validate against the declared schema, then write atomically. A
    # schema check after publication only tells you what you already shipped.
    try:
        panel = panel_schema.write(panel, panel_path)
        schema_status = "valid"
    except panel_schema.SchemaViolation as exc:
        schema_status = f"INVALID: {exc}"
        log.error("panel failed schema validation, not published: %s", exc)

    fetch_summary = FETCH_LOG.summary()
    FETCH_LOG.write_jsonl(out / "fetch_log.jsonl")

    manifest = {
        "as_of": str(as_of.date()),
        "generated_at": pd.Timestamp.utcnow().isoformat(),
        "commit": _git_commit(),
        "schema_version": panel_schema.SCHEMA_VERSION,
        "panel_schema_status": schema_status,
        "economies_tracked": len(ECONOMIES),
        "configs_present": len(available_configs()),
        "built": len(built_iso3),
        "built_this_pass": len(built),
        "resumed_from_checkpoint": len(resumed),
        "failed": len(broken),
        "not_configured": len(unconfigured),
        "panel_rows": int(len(panel)),
        # Failures are itemised, not counted, and kept apart from the
        # not-yet-configured list. "37 built" next to a silent 3 is how a fleet
        # quietly shrinks over months without anyone noticing.
        "failures": {r.iso3: r.error for r in broken},
        "awaiting_research": unconfigured,
        # What it tried, not only what worked.
        "retrieval": fetch_summary,
        "hosts_contacted": sorted(
            {a.url.split("/")[2] for a in FETCH_LOG.attempts if "//" in a.url}
        ),
        "per_country": {
            r.iso3: {
                "rows": int((panel["iso3"] == r.iso3).sum()) if len(panel) else 0,
                "channels_used": r.nowcast.channels_used if r.nowcast else [],
                "nowcast_from": (
                    str(r.nowcast.nowcast_from.date())
                    if r.nowcast and r.nowcast.nowcast_from is not None
                    else None
                ),
                "last_date": (
                    str(r.nowcast.series.index[-1].date()) if r.nowcast is not None else None
                ),
                "validation": r.provenance.get("stage1", {}).get("validation", {}).get("counts"),
                "revisions": len(r.provenance.get("stage1", {}).get("revisions_since_last_run", [])),
                "cross_checks": [
                    c.get("verdict", c.get("status"))
                    for c in r.provenance.get("stage1", {}).get("cross_checks", [])
                ],
            }
            for r in built
        },
    }

    manifest["surveys"] = _write_fleet_survey_artefacts(out)
    _write_fleet_charts(manifest, out)

    store.write_json(out / "MANIFEST.json", manifest)

    if settings().s3_output:
        store.sync_up(out, settings().s3_output)
    if settings().s3_state:
        store.sync_up(settings().cache_dir, f"{settings().s3_state.rstrip('/')}/cache")

    return panel, manifest


def _write_fleet_survey_artefacts(out: Path) -> dict:
    """Fleet-wide survey coverage, and the queue of work only a person can do.

    Two files, because they serve different readers. `surveys_fleet.md` answers
    "how much of the fleet can we reach unattended?"; `surveys_needs_human.md` is
    a worklist — every blocked survey across every country, with the steps, sorted
    so the cheapest wins come first.

    Countries with no catalog are counted separately from countries with no
    surveys. Collapsing those two is how thirty empty configs came to mean nothing
    at all.
    """
    from realcast.schemas import SurveyAccess

    configs: list[CountryConfig] = []
    for economy in ECONOMIES:
        path = COUNTRY_CONFIG_DIR / f"{economy.iso3.lower()}.yaml"
        if path.exists():
            try:
                configs.append(CountryConfig.load(path))
            except Exception as exc:  # noqa: BLE001
                log.warning("survey catalog: could not read %s: %s", path.name, exc)

    (out / "surveys_fleet.md").write_text(survey_catalog.render_fleet(configs), encoding="utf-8")

    blocked: list[tuple[str, str, object]] = []
    for config in configs:
        for record in config.survey_catalog:
            if record.needs_human:
                blocked.append((config.name, config.iso3, record))
    # Unestablished routes first: they are the cheapest to resolve and some are
    # not blocked at all, merely unprobed.
    blocked.sort(key=lambda t: (t[2].access is not SurveyAccess.UNKNOWN, t[0], t[2].name))

    lines = [
        "# Surveys needing human action",
        "",
        f"{len(blocked)} survey(s) across {len({b[1] for b in blocked})} country(ies) cannot be "
        "downloaded unattended.",
        "",
        "Unestablished routes are listed first — nobody has proved how to reach those, and "
        "some will turn out to need no human at all once probed.",
        "",
        "| Country | Survey | Blocker | Rounds | Date | What a human must do |",
        "|---|---|---|---|---|---|",
    ]
    for country, iso3, record in blocked:
        action = " ".join((record.human_action or "_not recorded_").split())
        lines.append(
            f"| {country} ({iso3}) | {record.name} | {record.access} | {record.rounds or '—'} "
            f"| {record.date_granularity} | {action} |"
        )
    lines.append("")
    (out / "surveys_needs_human.md").write_text("\n".join(lines), encoding="utf-8")

    catalogued = [c for c in configs if c.survey_catalog]
    return {
        "countries_with_a_catalog": len(catalogued),
        "countries_not_yet_scanned": len(configs) - len(catalogued),
        "surveys_found": sum(len(c.survey_catalog) for c in configs),
        "auto_downloadable": sum(
            1 for c in configs for r in c.survey_catalog if not r.needs_human
        ),
        "needs_human": len(blocked),
        "wired_as_channels": sum(len(c.surveys) for c in configs),
    }


def _write_fleet_charts(manifest: dict, out: Path) -> None:
    """Fleet coverage chart. Non-fatal, like the per-country ones."""
    from realcast import charts

    rows = [
        {"iso3": iso3, **info} for iso3, info in manifest.get("per_country", {}).items()
    ]
    try:
        charts.fleet_coverage_chart(rows, path=out / "chart_fleet_coverage.png")
    except Exception as exc:  # noqa: BLE001
        log.warning("fleet coverage chart not rendered: %s: %s", type(exc).__name__, exc)


def _read_country_artefacts(iso3: str) -> pd.DataFrame | None:
    """Re-read a resumed country's panel rows from its per-country output."""
    path = settings().output_dir / iso3 / f"nowcast_{iso3}.csv"
    provenance_path = settings().output_dir / iso3 / f"provenance_{iso3}.json"
    if not path.exists() or not provenance_path.exists():
        return None
    import json

    frame = pd.read_csv(path)
    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    basis = provenance.get("stage1", {}).get("price_basis", {})
    frame.insert(0, "iso3", iso3)
    frame["currency"] = provenance.get("currency", "")
    frame["cpi_base_period"] = basis.get("base_period", "")
    frame["cpi_fingerprint"] = basis.get("fingerprint", "")
    return frame


def _git_commit() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=Path(__file__).resolve().parent.parent,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except Exception:  # noqa: BLE001
        return "unknown"


def _slug(name: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in name.strip().lower()).strip("_")
