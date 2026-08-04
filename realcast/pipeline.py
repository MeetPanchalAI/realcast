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

from realcast import harmonise as harmoniser
from realcast import stage1 as stage1_builder
from realcast import stage2 as stage2_builder
from realcast import store
from realcast.config import COUNTRY_CONFIG_DIR, settings
from realcast.economies import ECONOMIES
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
            _write_country(config.iso3, nowcast, s1, s2, provenance)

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
    iso3: str,
    nowcast: harmoniser.Nowcast,
    s1: stage1_builder.Stage1Result,
    s2: stage2_builder.Stage2Result,
    provenance: dict,
) -> None:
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


def run_fleet(
    *,
    only: list[str] | None = None,
    as_of: pd.Timestamp | None = None,
    refresh: bool = False,
) -> tuple[pd.DataFrame, dict]:
    """Build every configured economy and assemble one panel."""
    as_of = pd.Timestamp(as_of or pd.Timestamp.utcnow().tz_localize(None)).normalize()
    targets = [e.iso3 for e in ECONOMIES if not only or e.iso3 in {o.upper() for o in only}]

    # Restore the parse cache before the first fetch, or every run starts cold.
    if settings().s3_state:
        store.sync_down(f"{settings().s3_state.rstrip('/')}/cache", settings().cache_dir)

    runs = [run_country(iso3, as_of=as_of, refresh=refresh) for iso3 in targets]
    built = [r for r in runs if r.ok and r.nowcast is not None]

    blocks = []
    for run in built:
        assert run.nowcast is not None
        frame = run.nowcast.to_frame().reset_index(names="date")
        frame.insert(0, "iso3", run.iso3)
        frame["currency"] = run.provenance.get("currency", "")
        blocks.append(frame)

    panel = (
        pd.concat(blocks, ignore_index=True).sort_values(["iso3", "date"])
        if blocks
        else pd.DataFrame(columns=["iso3", "date", "real_gdp_pc_lcu", "source", "currency"])
    )

    broken = [r for r in runs if not r.ok and r.configured]
    unconfigured = [r.iso3 for r in runs if not r.configured]

    manifest = {
        "as_of": str(as_of.date()),
        "generated_at": pd.Timestamp.utcnow().isoformat(),
        "commit": _git_commit(),
        "economies_tracked": len(ECONOMIES),
        "configs_present": len(available_configs()),
        "built": len(built),
        "failed": len(broken),
        "not_configured": len(unconfigured),
        "panel_rows": int(len(panel)),
        # Failures are itemised, not counted, and kept apart from the
        # not-yet-configured list. "37 built" next to a silent 3 is how a fleet
        # quietly shrinks over months without anyone noticing.
        "failures": {r.iso3: r.error for r in broken},
        "awaiting_research": unconfigured,
        "per_country": {
            r.iso3: {
                "rows": int((panel["iso3"] == r.iso3).sum()),
                "channels_used": r.nowcast.channels_used if r.nowcast else [],
                "nowcast_from": (
                    str(r.nowcast.nowcast_from.date())
                    if r.nowcast and r.nowcast.nowcast_from is not None
                    else None
                ),
                "last_date": (
                    str(r.nowcast.series.index[-1].date()) if r.nowcast is not None else None
                ),
            }
            for r in built
        },
    }

    out = settings().output_dir
    panel_path = out / "panel_all_countries.csv"
    store.write_text_atomic(panel_path, panel.to_csv(index=False))
    store.write_json(out / "MANIFEST.json", manifest)

    if settings().s3_output:
        store.sync_up(out, settings().s3_output)
    if settings().s3_state:
        store.sync_up(settings().cache_dir, f"{settings().s3_state.rstrip('/')}/cache")

    return panel, manifest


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
