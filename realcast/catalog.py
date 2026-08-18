"""The survey catalog, rendered for a human.

`CountryConfig.surveys` answers "what does the build run?". This answers the
question a person actually asks first: **what exists, what can a machine fetch
tonight, and what needs someone to go and do something?**

Those are different audiences and the ordering reflects it. Work a reader must
do comes first — anything blocked on a human, anything too sparse to carry a
series — because a report that opens with what already works buries the only part
that needs a decision. The full table follows for reference.

Nothing here is read by the build. This module renders; it never fetches, and it
never decides. Access grades come from the config, where they were written down
by whoever could point at a tool result proving them.
"""

from __future__ import annotations

from realcast.schemas import CountryConfig, DateGranularity, SurveyAccess, SurveyRecord

# The order a reader should meet blockers in: dead ends first, then things that
# merely cost effort.
_ACTION_ORDER = {
    SurveyAccess.NO_MICRODATA: 0,
    SurveyAccess.REQUEST: 1,
    SurveyAccess.REGISTRATION: 2,
    SurveyAccess.SCRAPE_REQUIRED: 3,
    SurveyAccess.UNKNOWN: 4,
    SurveyAccess.AUTO: 5,
}

_USABLE_DATES = (DateGranularity.DAY, DateGranularity.MONTH, DateGranularity.QUARTER)


def _period_span(record: SurveyRecord) -> str:
    if record.first_period and record.last_period:
        return f"{record.first_period}–{record.last_period}"
    return record.first_period or record.last_period or "—"


def _auto_cell(record: SurveyRecord) -> str:
    return "no — " + str(record.access) if record.needs_human else "yes"


def render_country(config: CountryConfig) -> str:
    """One country's catalog as markdown."""
    records = sorted(
        config.survey_catalog,
        key=lambda r: (_ACTION_ORDER.get(r.access, 9), not r.configured, r.name),
    )
    lines: list[str] = [f"# {config.name} ({config.iso3}) — household survey catalog", ""]

    if not records:
        lines += [
            "No catalog recorded. That is not the same as *no surveys exist* — it means",
            "nobody has looked, or the run predates the catalog. Re-run discovery before",
            "concluding anything about this country.",
            "",
        ]
        return "\n".join(lines)

    auto = [r for r in records if not r.needs_human]
    # `unknown` is held apart from the genuinely blocked. It means nobody
    # established the access route, not that a person is required — several turn
    # out to be auto once someone probes them. Reporting the two together
    # overstates how much work is left and buries the cheapest wins.
    unknown = [r for r in records if r.access is SurveyAccess.UNKNOWN]
    human = [r for r in records if r.needs_human and r.access is not SurveyAccess.UNKNOWN]
    sparse = [r for r in records if r.is_sparse]
    undated = [r for r in records if r.date_granularity not in _USABLE_DATES]

    lines += [
        f"{len(records)} survey(s) found · **{len(auto)} auto-downloadable** · "
        f"{len(human)} need a human · {len(unknown)} unestablished · "
        f"{len(config.surveys)} wired into the build",
        "",
    ]

    # --- what a person has to do ------------------------------------------
    lines += ["## ⚠️ Human intervention needed", ""]
    if not (human or unknown or sparse or undated):
        lines += ["Nothing. Every survey found is machine-fetchable and usable as-is.", ""]
    else:
        if unknown:
            lines += [
                "**Access route not established** — nobody has proved how to get these. "
                "Cheapest next step: probe them. Some are likely auto-downloadable.",
                "",
            ]
            for r in unknown:
                hint = r.human_action.replace("\n", " ").strip()
                lines.append(f"- {r.name}" + (f" — best lead: {hint}" if hint else ""))
            lines.append("")
        if human:
            lines += ["**Blocked on a person — cannot be downloaded unattended:**", ""]
            lines += ["| Survey | Why | What a human must do |", "|---|---|---|"]
            for r in human:
                action = r.human_action.replace("\n", " ").strip() or "_not recorded_"
                lines.append(f"| {r.name} | {r.access} | {action} |")
            lines.append("")
        if sparse:
            lines += [
                "**Too sparse to carry a series alone** — complement these manually:",
                "",
            ]
            lines += [f"- {r.name} — {r.rounds} round(s), {_period_span(r)}" for r in sparse]
            lines.append("")
        if undated:
            lines += [
                "**No usable within-year date** — a record dated only to the year or to a "
                "named wave cannot seed a sub-annual series:",
                "",
            ]
            lines += [f"- {r.name} — dated to {r.date_granularity}" for r in undated]
            lines.append("")

    # --- the table --------------------------------------------------------
    lines += [
        "## Quick reference",
        "",
        "| Survey | Institution | Periods | Within-year | Date | Sample | Income vars | "
        "Auto-download | In build | Flags |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in records:
        lines.append(
            f"| {r.name}{f' ({r.acronym})' if r.acronym else ''} "
            f"| {r.institution or '—'} "
            f"| {_period_span(r)} "
            f"| {r.within_year or '—'} "
            f"| {r.date_granularity}{f' ({r.date_variable})' if r.date_variable else ''} "
            f"| {f'{r.sample_size:,}' if r.sample_size else '—'} "
            f"| {', '.join(r.income_variables) or '—'} "
            f"| {_auto_cell(r)} "
            f"| {'yes' if r.configured else 'no'} "
            f"| {'; '.join(r.flags) or '—'} |"
        )
    lines.append("")

    # --- per survey -------------------------------------------------------
    for r in records:
        lines += [f"## {r.name}" + (f" ({r.acronym})" if r.acronym else ""), ""]
        if r.institution:
            lines.append(f"- **Institution**: {r.institution}")
        lines.append(f"- **Access**: {r.access}" + (
            f" — {r.human_action}" if r.needs_human and r.human_action else ""
        ))
        if r.evidence:
            lines.append(f"- **Verified by**: {r.evidence}")
        lines.append(f"- **Coverage**: {_period_span(r)}" + (
            f", {r.within_year}" if r.within_year else ""
        ))
        lines.append(
            f"- **Date granularity**: {r.date_granularity}"
            + (f" via `{r.date_variable}`" if r.date_variable else "")
        )
        if r.income_variables:
            lines.append(f"- **Income variables**: {', '.join(f'`{v}`' for v in r.income_variables)}")
        if r.sample_size:
            lines.append(f"- **Sample size**: {r.sample_size:,}")
        for label, url in (
            ("Index", r.index_url), ("Template", r.url_template),
            ("File", r.download_url), ("Source", r.source_url),
        ):
            if url:
                lines.append(f"- **{label}**: {url}")
        if r.configured:
            lines.append("- **In the build**: yes, wired in as a channel")
        else:
            lines.append(f"- **Not in the build**: {r.not_configured_reason}")
        if r.notes:
            lines.append(f"- {r.notes}")
        lines.append("")

    return "\n".join(lines)


def render_fleet(configs: list[CountryConfig]) -> str:
    """One row per country: how much is reachable without a person."""
    lines = [
        "# Survey catalog — fleet",
        "",
        "| Country | Surveys found | Auto-downloadable | Need a human | In build |",
        "|---|---|---|---|---|",
    ]
    total = auto_total = human_total = built = 0
    for config in sorted(configs, key=lambda c: c.iso3):
        records = config.survey_catalog
        auto = sum(1 for r in records if not r.needs_human)
        human = sum(1 for r in records if r.needs_human)
        total += len(records)
        auto_total += auto
        human_total += human
        built += len(config.surveys)
        found = str(len(records)) if records else "**not scanned**"
        lines.append(
            f"| {config.name} ({config.iso3}) | {found} | {auto} | {human} | {len(config.surveys)} |"
        )
    lines += [
        f"| **Total** | **{total}** | **{auto_total}** | **{human_total}** | **{built}** |",
        "",
        "A country showing **not scanned** has an empty catalog — nobody has looked yet.",
        "That is different from a country with 0 surveys found, and the two must not be",
        "read the same way.",
        "",
    ]
    return "\n".join(lines)
