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
    restart: bool = typer.Option(
        False, help="Discard the checkpoint and rebuild every country from scratch"
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Build every configured economy and publish one panel.

    Resumable: a country already built for this run date and config is skipped.
    """
    _setup_logging(verbose)
    from realcast.pipeline import run_fleet

    subset = [s.strip() for s in only.split(",") if s.strip()] or None
    panel, manifest = run_fleet(
        only=subset,
        as_of=pd.Timestamp(as_of) if as_of else None,
        refresh=refresh,
        restart=restart,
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

    if manifest["resumed_from_checkpoint"]:
        typer.echo(f"  resumed {manifest['resumed_from_checkpoint']} from checkpoint")
    if not manifest["panel_schema_status"].startswith("valid"):
        typer.secho(f"  SCHEMA {manifest['panel_schema_status']}", fg=typer.colors.RED)

    retrieval = manifest["retrieval"]
    typer.echo(
        f"  retrieval: {retrieval['requests_attempted']} attempt(s), "
        f"{retrieval['retries']} retr(y/ies), {len(retrieval['failures'])} failure(s) "
        f"-> outputs/fetch_log.jsonl"
    )
    for iso3, detail in manifest["per_country"].items():
        for verdict in detail.get("cross_checks") or []:
            if isinstance(verdict, str) and "CONFLICT" in verdict:
                typer.secho(f"  CONFLICT {iso3}: {verdict}", fg=typer.colors.YELLOW)
        if detail.get("revisions"):
            typer.echo(f"  {iso3}: {detail['revisions']} source revision(s) since last run")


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
def doctor() -> None:
    """Check every host the configs depend on is reachable. Fetches no series.

    Answers "what can this actually touch" concretely, rather than leaving it to
    be discovered mid-run by a build that then reports a country as failed.
    """
    _setup_logging(False)
    import requests

    from realcast.config import settings as _settings
    from realcast.pipeline import available_configs

    hosts = {
        "api.worldbank.org": f"{__import__('realcast.sources.worldbank', fromlist=['API']).API}"
        "/country/BRA/indicator/SP.POP.TOTL?format=json&per_page=1",
        "api.db.nomics.world": "https://api.db.nomics.world/v22/providers",
    }
    # Any host a committed config names, so a national-office source is checked too.
    for iso3 in available_configs():
        try:
            config = CountryConfig.load(COUNTRY_CONFIG_DIR / f"{iso3.lower()}.yaml")
        except Exception:  # noqa: BLE001
            continue
        for spec in (config.gdp_quarterly, config.gdp_annual, config.population, config.cpi):
            if spec.source_url.startswith("http"):
                hosts.setdefault(spec.source_url.split("/")[2], spec.source_url)
        for survey in config.surveys:
            if survey.index_url.startswith("http"):
                hosts.setdefault(survey.index_url.split("/")[2], survey.index_url)

    typer.secho(f"checking {len(hosts)} host(s)\n", bold=True)
    failed = 0
    for host, probe in sorted(hosts.items()):
        try:
            response = requests.get(
                probe,
                timeout=_settings().http_timeout,
                headers={"User-Agent": _settings().user_agent},
            )
            colour = typer.colors.GREEN if response.ok else typer.colors.YELLOW
            typer.secho(f"  {response.status_code}  {host}", fg=colour)
            failed += 0 if response.ok else 1
        except requests.RequestException as exc:
            failed += 1
            typer.secho(f"  ---  {host}  {type(exc).__name__}: {exc}", fg=typer.colors.RED)

    typer.echo(f"\nanthropic credentials: {'present' if _has_anthropic_credentials() else 'ABSENT'}")
    typer.echo("  (needed only for `realcast research`; the scheduled build makes no LLM calls)")
    if failed:
        raise typer.Exit(1)


def _has_anthropic_credentials() -> bool:
    """Whether an Anthropic credential is resolvable, without making a request.

    The SDK also accepts an `ant auth login` profile, so a missing env var is not
    proof of a missing credential — checking only the env var would refuse to run
    for a correctly-authenticated user.
    """
    import os
    from pathlib import Path as _Path

    if os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"):
        return True
    config_dir = os.getenv("ANTHROPIC_CONFIG_DIR")
    candidates = [_Path(config_dir) if config_dir else _Path.home() / ".config" / "anthropic"]
    if os.name == "nt":
        appdata = os.getenv("APPDATA")
        if appdata:
            candidates.append(_Path(appdata) / "Anthropic")
    return any((c / "credentials").is_dir() and any((c / "credentials").iterdir()) for c in candidates if c.exists())


@app.command()
def discover(
    only: str = typer.Option("", help="Comma-separated ISO3 subset; default is every economy that needs it"),
    rescan: bool = typer.Option(False, help="Re-scan countries that already have a catalog"),
    restart: bool = typer.Option(False, help="Ignore the checkpoint and start over"),
    limit: int = typer.Option(0, help="Stop after N countries (for a pilot)"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Research surveys across the whole fleet, not one country at a time.

    Full research where no config exists, the survey pass where one does. Results
    are written as `<iso3>.candidate.yaml` for review — committed configs are never
    touched, so a re-run cannot regress a country that already builds.

    Resumable: progress is checkpointed after each country, and re-invoking skips
    what is done. Expect hours for the full fleet.
    """
    _setup_logging(verbose)
    from realcast import discover_fleet

    try:
        summary = discover_fleet.run(
            {c.strip().upper() for c in only.split(",") if c.strip()} or None,
            rescan=rescan,
            resume=not restart,
            limit=limit or None,
        )
    except RuntimeError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from exc

    typer.echo(
        f"\n{summary['attempted']} attempted · {summary['surveys_found']} surveys found · "
        f"{summary['auto_downloadable']} auto-downloadable · {summary['needs_human']} need a human"
    )
    if summary["failed"]:
        typer.secho(f"no config produced for: {', '.join(summary['failed'])}", fg=typer.colors.YELLOW)
    typer.echo("review the candidates, then promote with `cp <iso3>.candidate.yaml <iso3>.yaml`")


@app.command()
def catalog(
    iso3: str = typer.Option("", help="ISO3 code; omit for a fleet-wide summary"),
    out: str = typer.Option("", help="Write markdown here instead of stdout"),
    candidate: bool = typer.Option(
        False, help="Read <iso3>.candidate.yaml — a fresh research result, not yet promoted"
    ),
) -> None:
    """What household surveys each country publishes, and which need a human.

    Reads committed configs only — renders what discovery already recorded, and
    fetches nothing. A country with an empty catalog has not been scanned; that is
    reported as such rather than as "no surveys exist".
    """
    from pathlib import Path

    from realcast import catalog as catalog_report

    suffix = ".candidate.yaml" if candidate else ".yaml"
    if iso3:
        economy = lookup(iso3)
        path = COUNTRY_CONFIG_DIR / f"{economy.iso3.lower()}{suffix}"
        if not path.exists():
            typer.secho(f"no {path.name} for {economy.iso3}", fg=typer.colors.RED, err=True)
            raise typer.Exit(1)
        text = catalog_report.render_country(CountryConfig.load(path))
    else:
        configs = []
        for economy in ECONOMIES:
            path = COUNTRY_CONFIG_DIR / f"{economy.iso3.lower()}{suffix}"
            if path.exists():
                configs.append(CountryConfig.load(path))
        text = catalog_report.render_fleet(configs)

    if out:
        Path(out).write_text(text, encoding="utf-8")
        typer.echo(f"catalog -> {out}")
    else:
        typer.echo(text)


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

    # Fail before doing any work. The SDK constructs happily without a credential
    # and only fails at the first request, which on a long research run means the
    # error arrives after the work rather than instead of it.
    from realcast.agent import research_country, resolve

    try:
        provider = resolve()
    except RuntimeError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from exc

    typer.echo(f"provider: {provider.name}, model {provider.model}")
    if provider.verification_is_harness_side:
        typer.echo(
            "  no server-side web search on this provider — source verification runs "
            "through this repo's own fetch layer, logged like any other request"
        )

    economy = lookup(iso3)
    path = COUNTRY_CONFIG_DIR / f"{economy.iso3.lower()}.yaml"
    if path.exists() and not overwrite:
        typer.secho(f"{path} already exists; pass --overwrite to replace it", fg=typer.colors.YELLOW)
        raise typer.Exit(1)

    result = research_country(economy, extra_guidance=guidance, provider=provider)
    report_path = COUNTRY_CONFIG_DIR / f"{economy.iso3.lower()}_research.md"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(result.report, encoding="utf-8")

    typer.echo(
        f"\n{result.rounds} round(s), {result.tool_calls} tool call(s), "
        f"{result.probes} source probe(s)"
    )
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
