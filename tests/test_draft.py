"""The agent's draft schema against the config schema it has to produce.

`ConfigDraft` is the tool schema handed to the model, and `to_config()` turns it into
a real `CountryConfig`. A field present on the config but absent from the draft is
therefore not a missing feature — it is a field the agent is *unable to express*, and
the loss is silent: `to_config()` fills it from the config default, so the emitted YAML
still shows a plausible-looking value.

That cost a working Brazil config. `SurveyDraft` had no `column_spec`, so a fixed-width
survey could never be configured; the agent called `parse_layout` ten times against the
same layout dictionary and emitted `column_spec: {}`, which reads exactly like an agent
that did not bother. `income_basis`, `income_unit` and `reference_period` were missing
the same way, while the system prompt instructed the model to record all three.
"""

from __future__ import annotations

import pytest

from realcast.agent.draft import ConfigDraft, SeriesDraft, SurveyDraft
from realcast.schemas import CountryConfig, SeriesSpec, SurveySpec


@pytest.mark.parametrize(
    ("draft", "spec"),
    [(SurveyDraft, SurveySpec), (SeriesDraft, SeriesSpec), (ConfigDraft, CountryConfig)],
    ids=["survey", "series", "config"],
)
def test_draft_can_express_every_spec_field(draft, spec):
    """Anything the config accepts, the agent must be able to propose."""
    missing = set(spec.model_fields) - set(draft.model_fields)
    # Review bookkeeping is written by a human after the fact, never by the agent.
    missing -= {"reviewed_by", "reviewed_on"}
    assert not missing, (
        f"{spec.__name__} accepts {sorted(missing)} but {draft.__name__} cannot express "
        f"them; the agent will silently emit the default instead"
    )


def test_a_fixed_width_column_spec_survives_to_the_config():
    """The specific loss: parse_layout's output has to reach the built config."""
    layout = {"Ano": (1, 4), "Trimestre": (5, 1), "V403312": (200, 8), "V1028": (50, 15)}
    draft = SurveyDraft(
        name="PNADC",
        measure="nominal_wage",
        date_assignment="interview_quarter",
        file_format="fixed_width",
        value_column="V403312",
        weight_column="V1028",
        date_column="Ano,Trimestre",
        column_spec=layout,
        access_tier="open",
    )
    built = SurveySpec(**draft.model_dump())
    assert built.column_spec == layout, "column_spec was dropped between draft and config"


def test_definitional_metadata_survives_to_the_config():
    """Gross vs net and household vs equivalized move the number by 20-30%."""
    draft = SurveyDraft(
        name="PNADC",
        measure="household_income",
        date_assignment="interview_quarter",
        file_format="csv",
        value_column="income",
        date_column="Ano,Trimestre",
        access_tier="open",
        income_basis="net",
        income_unit="equivalized",
        reference_period="monthly",
    )
    built = SurveySpec(**draft.model_dump())
    assert built.income_basis.value == "net"
    assert built.income_unit.value == "equivalized"
    assert built.reference_period.value == "monthly"
