"""Which Claude to talk to, and what that provider can actually do.

Three transports, one interface. The differences that matter are not stylistic —
they change what the agent is *able* to do, so they are declared in a capability
record rather than discovered by a call failing halfway through a research run.

**Amazon Bedrock** needs two things that are easy to get wrong:

* An **inference-profile** model ID with a regional prefix (``us.anthropic.…``).
  The bare ``anthropic.claude-…`` ID shown in the Bedrock model catalogue is *not
  invocable* and fails with a confusing validation error.
* A **one-time use-case form** per Anthropic model, in the AWS console. Until it
  is submitted the model returns `PermissionDeniedError`, which reads like a
  credentials problem and is not one.

Bedrock also has **no server-side web search or web fetch**. Verification is
unaffected — that runs through this repo's own fetch layer either way, which is
better provenance than model-side search, because every check is a real, logged,
deterministic HTTP request the harness made rather than something the model
reports having seen.

What the gap actually costs is **discovery**, and for a long time this docstring
claimed otherwise. Verifying a URL and finding one are different jobs. Without
search the agent has to produce a candidate microdata URL from recollection alone,
and the harness can only confirm or refute what it is handed — so a country whose
naming convention the model does not happen to remember is unreachable, and the
run reports "listing did not resolve" as though the survey were the problem.

The fix is that search does not have to be server-side. `EXA_API_KEY` turns on a
harness-side `web_search` tool (`agent/tools.py`) available on every provider,
Bedrock included; it is declared only when the provider has no hosted search of
its own, so first-party runs keep using Anthropic's. Provenance is unchanged:
search proposes a URL, and the harness tools still decide what is really there.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

import anthropic

log = logging.getLogger(__name__)

# Bedrock throttles hard under the burst pattern an agentic loop produces
# (call -> tool -> call -> …). A small fixed pause before each model call spreads
# the burst; without it a multi-country batch reliably trips the rate limit.
BEDROCK_PACING_SECONDS = 2.0


@dataclass(frozen=True)
class Provider:
    """A configured client plus an honest account of its limits."""

    name: str
    client: object
    model: str
    supports_web_search: bool
    supports_server_fallbacks: bool
    pacing_seconds: float = 0.0

    @property
    def verification_is_harness_side(self) -> bool:
        """True when the agent cannot search the web and must use our tools."""
        return not self.supports_web_search

    def server_tools(self) -> list[dict]:
        """Anthropic-hosted tools to add to the request, if this provider runs them.

        This is what closes the survey gap. `list_files` can only enumerate a
        microdata directory once someone knows its URL, and without search the agent
        has to guess one from memory — which is why every `surveys:` list is empty.
        Search finds the URL; `list_files` then proves it resolves, so the harness
        still decides what is real.

        No beta header: both tools are GA on the first-party API. `web_fetch` only
        retrieves URLs already present in the conversation, so it is useful strictly
        after a search has put one there. `code_execution` is deliberately absent —
        the 20260209 tools run it internally for result filtering, and declaring a
        second execution environment confuses the model.

        Empty on Bedrock, which hosts neither tool. That is a platform gap, not a
        configuration one, and the harness tools remain the fallback.
        """
        if not self.supports_web_search:
            return []
        return [
            {"type": "web_search_20260209", "name": "web_search", "max_uses": 15},
            {"type": "web_fetch_20260209", "name": "web_fetch", "max_uses": 15},
        ]

    @property
    def needs_harness_search(self) -> bool:
        """True when this provider has no hosted search and Exa can stand in.

        Keeps the two search routes mutually exclusive. Declaring both would give
        the model two tools for one job and no basis for choosing between them.
        """
        return not self.supports_web_search and bool(os.getenv("EXA_API_KEY"))


def load_env_file(path: Path | None = None) -> None:
    """Load a .env into the process environment without overriding what is set.

    Kept explicit rather than implicit at import time: a research run reads
    credentials, and that should happen where it can be seen in a traceback.
    """
    candidates = [path] if path else [
        Path(os.getenv("REALCAST_ENV_FILE", "")) if os.getenv("REALCAST_ENV_FILE") else None,
        Path(__file__).resolve().parents[2] / ".env",
    ]
    for candidate in candidates:
        if candidate and candidate.exists():
            for line in candidate.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
            log.debug("loaded environment from %s", candidate)
            return


def _normalise_bedrock_model(model: str) -> str:
    """Rewrite a bare catalogue ID into an invocable inference profile."""
    if model.startswith("anthropic."):
        rewritten = f"us.{model}"
        log.warning(
            "Bedrock model %r is a bare catalogue ID and is not invocable; "
            "using the inference profile %r instead",
            model,
            rewritten,
        )
        return rewritten
    return model


def resolve(preference: str = "") -> Provider:
    """Pick a provider from the environment.

    Order: an explicit `preference`, then `REALCAST_PROVIDER`, then whichever
    credential is actually present — Bedrock before first-party, because a
    configured Bedrock token is a deliberate choice and a stray
    `ANTHROPIC_API_KEY` often is not.
    """
    load_env_file()
    wanted = (preference or os.getenv("REALCAST_PROVIDER") or "").strip().lower()

    has_bedrock = bool(os.getenv("AWS_BEARER_TOKEN_BEDROCK") or os.getenv("AWS_ACCESS_KEY_ID"))
    has_first_party = bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"))

    if not wanted:
        wanted = "bedrock" if has_bedrock else "anthropic" if has_first_party else ""

    if wanted == "bedrock":
        region = os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION")
        if not region:
            raise RuntimeError(
                "Bedrock needs AWS_REGION (or AWS_DEFAULT_REGION). The Bedrock client has "
                "no default region, unlike the first-party client."
            )
        if not has_bedrock:
            raise RuntimeError(
                "no Bedrock credential found. Set AWS_BEARER_TOKEN_BEDROCK (a Bedrock API "
                "key) or standard AWS credentials."
            )
        model = _normalise_bedrock_model(
            os.getenv("BEDROCK_MODEL_ID") or "us.anthropic.claude-opus-4-5-20251101-v1:0"
        )
        # Generous timeout and retries: a research turn with several tool calls is
        # long, and Bedrock throttling is common enough to be routine.
        client = anthropic.AnthropicBedrock(
            aws_region=region, max_retries=5, timeout=600.0
        )
        log.info("provider: AWS Bedrock, region %s, model %s", region, model)
        return Provider(
            name="bedrock",
            client=client,
            model=model,
            # The single most consequential difference. Verified against the
            # platform availability matrix, not assumed.
            supports_web_search=False,
            supports_server_fallbacks=False,
            pacing_seconds=BEDROCK_PACING_SECONDS,
        )

    if wanted == "aws":
        # Claude Platform on AWS — Anthropic-operated, AWS IAM and Marketplace
        # billing, and full API parity including web search. A different product
        # from Bedrock despite both being "Claude on AWS".
        region = os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION")
        workspace = os.getenv("ANTHROPIC_AWS_WORKSPACE_ID")
        if not region or not workspace:
            raise RuntimeError(
                "Claude Platform on AWS needs AWS_REGION and ANTHROPIC_AWS_WORKSPACE_ID; "
                "neither has a default."
            )
        client = anthropic.AnthropicAWS(max_retries=5, timeout=600.0)
        model = os.getenv("REALCAST_MODEL") or "claude-opus-5"
        log.info("provider: Claude Platform on AWS, region %s, model %s", region, model)
        return Provider(
            name="aws",
            client=client,
            model=model,
            supports_web_search=True,
            supports_server_fallbacks=False,
        )

    if wanted == "anthropic":
        client = anthropic.Anthropic(max_retries=5, timeout=600.0)
        model = os.getenv("REALCAST_MODEL") or "claude-opus-5"
        log.info("provider: Anthropic API, model %s", model)
        return Provider(
            name="anthropic",
            client=client,
            model=model,
            supports_web_search=True,
            supports_server_fallbacks=True,
        )

    raise RuntimeError(
        "no Claude credential found. Set one of:\n"
        "  AWS_BEARER_TOKEN_BEDROCK + AWS_REGION   (Amazon Bedrock)\n"
        "  ANTHROPIC_API_KEY                       (Anthropic API)\n"
        "  AWS_REGION + ANTHROPIC_AWS_WORKSPACE_ID (Claude Platform on AWS)\n"
        "Only `realcast research` needs this; `run` and `fleet` make no LLM calls."
    )


def explain_permission_denied(model: str) -> str:
    """The actionable message for Bedrock's most confusing failure."""
    return (
        f"Bedrock denied access to {model}. Anthropic models on Bedrock need a one-time "
        f"use-case form before they are invocable: AWS console -> Bedrock -> Model catalog "
        f"-> open the Claude model -> submit the form (it is instant), then re-run. This "
        f"is not a credentials problem, though it reads like one."
    )
