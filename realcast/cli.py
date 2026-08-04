"""Command line entry point.

    realcast status                      # which of the 40 are buildable
    realcast research --iso3 MEX         # agentic discovery -> draft config
    realcast run --iso3 MEX              # build one country
    realcast fleet                       # build all 40, publish the panel
    realcast check --iso3 MEX            # verify sources resolve, build nothing
"""

from __future__ import annotations

import logging
import sys

import pandas as pd
import typer

from realcast.config import COUNTRY_CONFIG_DIR
from realcast.economies import ECONOMIES, lookup
from realcast.schemas import CountryConfig

app = typer.Typer(add_completion=False, help="Real GDP per capita nowcast, 40 largest economies.")


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)-28s %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stderr,
    )


@app.command()
def status() -> None:
    """Report which economies have a config and what each one can build."""
    from realcast.pipeline import available_configs

    present = set(available_configs())
    typer.echo(f"{len(present)} of {len(ECONOMIES)} economies have a config.\n")

    rows = []
    for economy in ECONOMIES:
        if economy.iso3 not in present:
            rows.append((economy.iso3, economy.name, "no config", "-", "-"))
            continue
        try:
            config = CountryConfig.load(COUNTRY_CONFIG_DIR / f"{economy.iso3.lower()}.yaml")
            wage = "yes" if config.wage_monthly else "none published"
            rows.append((economy.iso3, economy.name, "ready", wage, str(len(config.surveys))))
        except Exception as exc:  # noqa: BLE001
            rows.append((economy.iso3, economy.name, f"invalid: {exc}"[:40], "-", "-"))

    typer.echo(f"{'ISO3':<5} {'Country':<24} {'Status':<42} {'Wages':<15} Surveys")
    for iso3, name, state, wage, surveys in rows:
        typer.echo(f"{iso3:<5} {name:<24} {state:<42} {wage:<15} {surveys}")


@app.command()
def run(
    iso3: str = typer.Option(..., help="ISO3 code, e.g. MEX"),
    as_of: str = typer.Option("", help="Run date (YYYY-MM-DD); defaults to today, UTC"),
    refresh: bool = typer.Option(False, help="Bypass the HTTP cache"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Build one country end to end."""
    _setup_logging(verbose)
    from realcast.pipeline import run_country

    economy = lookup(iso3)
    result = run_country(
        economy.iso3, as_of=pd.Timestamp(as_of) if as_of else None, refresh=refresh
    )

    if not result.ok or result.nowcast is None:
        typer.secho(f"{economy.iso3} failed: {result.error}", fg=typer.colors.RED, err=True)
        raise typer.Exit(1)

    nowcast = result.nowcast
    typer.secho(f"\n{economy.name} ({economy.iso3}) — real GDP per capita, {economy.currency}", bold=True)
    typer.echo(f"  span            {nowcast.series.index[0].date()} .. {nowcast.series.index[-1].date()}")
    typer.echo(f"  latest          {nowcast.series.iloc[-1]:,.2f} {economy.currency} (annualised, {nowcast.series.index[-1].date()})")
    typer.echo(f"  nowcast from    {nowcast.nowcast_from.date() if nowcast.nowcast_from is not None else 'not extended past Stage 1'}")
    typer.echo(f"  channels used   {', '.join(nowcast.channels_used) or 'Stage 1 only'}")
    for channel, reason in nowcast.channels_rejected.items():
        typer.echo(f"  rejected        {channel}: {reason}")


@app.command()
def fleet(
    only: str = typer.Option("", help="Comma-separated ISO3 subset; default is all 40"),
    as_of: str = typer.Option("", help="Run date (YYYY-MM-DD)"),
    refresh: bool = typer.Option(False, help="Bypass the HTTP cache"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Build every configured economy and publish one panel."""
    _setup_logging(verbose)
    from realcast.pipeline import run_fleet

    subset = [s.strip() for s in only.split(",") if s.strip()] or None
    panel, manifest = run_fleet(
        only=subset, as_of=pd.Timestamp(as_of) if as_of else None, refresh=refresh
    )

    typer.secho(
        f"\nbuilt {manifest['built']}/{manifest['configs_present']} configured "
        f"({manifest['economies_tracked']} tracked), {manifest['panel_rows']:,} rows",
        bold=True,
    )
    # Real failures are printed individually, never just counted — that is how a
    # fleet silently shrinks. Not-yet-researched countries are summarised, so a
    # genuine regression cannot hide among them.
    for iso3, error in manifest["failures"].items():
        typer.secho(f"  FAILED {iso3}: {error}", fg=typer.colors.RED)
    if manifest["not_configured"]:
        typer.secho(
            f"  {manifest['not_configured']} awaiting research: "
            f"{', '.join(manifest['awaiting_research'])}",
            fg=typer.colors.YELLOW,
        )


@app.command()
def check(
    iso3: str = typer.Option(..., help="ISO3 code"),
    refresh: bool = typer.Option(False, help="Bypass the HTTP cache"),
) -> None:
    """Verify every configured source resolves. Builds nothing."""
    _setup_logging(False)
    from realcast.sources import load_series

    economy = lookup(iso3)
    config = CountryConfig.load(COUNTRY_CONFIG_DIR / f"{economy.iso3.lower()}.yaml")

    fields = [
        ("quarterly GDP", config.gdp_quarterly),
        ("annual GDP", config.gdp_annual),
        ("population", config.population),
        ("monthly CPI", config.cpi),
    ]
    if config.wage_monthly:
        fields.append(("monthly wage", config.wage_monthly))

    failed = 0
    for label, spec in fields:
        try:
            series, meta = load_series(spec, economy.iso3, refresh=refresh)
            typer.secho(
                f"  ok    {label:<15} {len(series):>5} obs  {series.index[0]}..{series.index[-1]}",
                fg=typer.colors.GREEN,
            )
        except Exception as exc:  # noqa: BLE001
            failed += 1
            typer.secho(f"  FAIL  {label:<15} {type(exc).__name__}: {exc}", fg=typer.colors.RED)

    for spec in config.surveys:
        typer.echo(f"  survey  {spec.name} ({spec.date_assignment}, tier={spec.access_tier})")

    if failed:
        raise typer.Exit(1)


@app.command()
def research(
    iso3: str = typer.Option(..., help="ISO3 code"),
    guidance: str = typer.Option("", help="Extra instructions for the agent"),
    overwrite: bool = typer.Option(False, help="Replace an existing config"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Research a country's sources and draft a config for human review.

    This is the only command that calls an LLM. The output is a proposal: read the
    diff before committing it.
    """
    _setup_logging(verbose)
    from realcast.agent import research_country

    economy = lookup(iso3)
    path = COUNTRY_CONFIG_DIR / f"{economy.iso3.lower()}.yaml"
    if path.exists() and not overwrite:
        typer.secho(f"{path} already exists; pass --overwrite to replace it", fg=typer.colors.YELLOW)
        raise typer.Exit(1)

    result = research_country(economy, extra_guidance=guidance)
    report_path = COUNTRY_CONFIG_DIR / f"{economy.iso3.lower()}_research.md"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(result.report, encoding="utf-8")

    typer.echo(f"\n{result.searches} search(es), {result.fetches} fetch(es)")
    typer.echo(f"research notes -> {report_path}")

    for error in result.errors:
        typer.secho(f"  {error}", fg=typer.colors.RED)

    if result.config is None:
        typer.secho("no valid config produced; read the research notes", fg=typer.colors.RED)
        raise typer.Exit(1)

    result.config.dump(path)
    typer.secho(f"draft config -> {path}", fg=typer.colors.GREEN)
    if result.draft and result.draft.open_questions:
        typer.secho("\nOpen questions for a reviewer:", bold=True)
        for question in result.draft.open_questions:
            typer.echo(f"  - {question}")
    typer.secho(f"\nReview it before committing:  git diff {path}", bold=True)


if __name__ == "__main__":
    app()
