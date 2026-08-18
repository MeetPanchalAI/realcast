"""Runtime configuration, resolved once from the environment.

Every path is a `Path` locally or an `s3://` URI on SageMaker; `realcast.store`
handles both, so nothing downstream branches on which it got.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, Field

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = REPO_ROOT / "configs"
COUNTRY_CONFIG_DIR = CONFIG_DIR / "countries"


class Settings(BaseModel):
    """Process-wide settings. Immutable once built."""

    data_dir: Path = Field(default=REPO_ROOT / "data")
    cache_dir: Path = Field(default=REPO_ROOT / "data" / "cache")
    output_dir: Path = Field(default=REPO_ROOT / "outputs")

    s3_state: str | None = None
    s3_data: str | None = None
    s3_output: str | None = None

    http_delay: float = 0.5
    http_timeout: int = 60
    user_agent: str = "realcast/0.1 (research nowcast; contact via repo)"

    # How many *uncached* survey periods one country may pull in a single run.
    # Without a bound, a cold backfill blocks the fleet: Brazil's PNADC is 57
    # archives and IBGE served them at ~20 minutes each, which is eleven hours
    # during which thirty other countries wait for a survey they do not need.
    #
    # Cached periods never count against this, so the cap costs nothing once a
    # country is warm — it only spreads the first fill across runs. Newest
    # periods are taken first because those are the ones a nowcast needs; history
    # arrives on later runs and only sharpens the bridge fit.
    survey_max_new_periods: int = 16

    # The base period every CPI in the run is rebased to. Fixing it here — not
    # per country — is what makes the "same CPI, same base" guard checkable.
    cpi_base_period: str = "2015"

    anthropic_model: str = "claude-opus-5"

    @classmethod
    def from_env(cls) -> Settings:
        def path_env(key: str, default: Path) -> Path:
            raw = os.getenv(key)
            return Path(raw).expanduser() if raw else default

        return cls(
            data_dir=path_env("REALCAST_DATA_DIR", REPO_ROOT / "data"),
            cache_dir=path_env("REALCAST_CACHE_DIR", REPO_ROOT / "data" / "cache"),
            output_dir=path_env("REALCAST_OUTPUT_DIR", REPO_ROOT / "outputs"),
            s3_state=os.getenv("REALCAST_S3_STATE") or None,
            s3_data=os.getenv("REALCAST_S3_DATA") or None,
            s3_output=os.getenv("REALCAST_S3_OUTPUT") or None,
            http_delay=float(os.getenv("REALCAST_HTTP_DELAY", "0.5")),
            http_timeout=int(os.getenv("REALCAST_HTTP_TIMEOUT", "60")),
            survey_max_new_periods=int(os.getenv("REALCAST_SURVEY_MAX_NEW_PERIODS", "16")),
            cpi_base_period=os.getenv("REALCAST_CPI_BASE", "2015"),
            anthropic_model=os.getenv("REALCAST_MODEL", "claude-opus-5"),
        )

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.cache_dir, self.output_dir):
            d.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def settings() -> Settings:
    s = Settings.from_env()
    s.ensure_dirs()
    return s
