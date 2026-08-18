"""The agentic layer — research and discovery only.

Kept strictly out of the scheduled build. `realcast run` and `realcast fleet` make
no LLM calls; only `realcast research` does. That separation is what makes the
published panel reproducible: the same commit and the same source data give the
same numbers, every time.
"""

from realcast.agent.draft import ConfigDraft
from realcast.agent.provider import Provider, resolve
from realcast.agent.research import ResearchResult, research_country

__all__ = ["ConfigDraft", "Provider", "ResearchResult", "research_country", "resolve"]
