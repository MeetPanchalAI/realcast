"""Cached, rate-limited HTTP.

The scheduled build runs daily against public statistical APIs. Most days
nothing has changed, so every response is cached on disk keyed by URL. On
SageMaker the cache directory is synced to S3 (`REALCAST_S3_STATE`) between runs
— without that, each run re-downloads everything and a survey backfill that
should take seconds takes hours.

Failures are deliberately loud. A source that returns 404 because a code changed
must raise, not return an empty frame: an empty frame propagates as "this
country has no recent data", which looks exactly like a genuine publication lag.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from pathlib import Path
from typing import Any

import requests

from realcast.config import settings

log = logging.getLogger(__name__)

_last_request_at: dict[str, float] = {}


class FetchError(RuntimeError):
    """A source could not be fetched. Never swallowed into an empty result."""


def _cache_path(url: str, suffix: str) -> Path:
    digest = hashlib.sha256(url.encode()).hexdigest()[:20]
    return settings().cache_dir / "http" / f"{digest}{suffix}"


def _throttle(url: str) -> None:
    """Space out requests to the same host. These are free public APIs."""
    host = url.split("/")[2] if "//" in url else url
    delay = settings().http_delay
    elapsed = time.monotonic() - _last_request_at.get(host, 0.0)
    if elapsed < delay:
        time.sleep(delay - elapsed)
    _last_request_at[host] = time.monotonic()


def fetch_text(url: str, *, refresh: bool = False, suffix: str = ".txt") -> str:
    """GET `url` as text, through the on-disk cache."""
    path = _cache_path(url, suffix)
    if path.exists() and not refresh:
        return path.read_text(encoding="utf-8", errors="replace")

    _throttle(url)
    log.debug("fetching %s", url)
    try:
        response = requests.get(
            url,
            timeout=settings().http_timeout,
            headers={"User-Agent": settings().user_agent},
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        raise FetchError(f"could not fetch {url}: {exc}") from exc

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(response.text, encoding="utf-8")
    return response.text


def fetch_json(url: str, *, refresh: bool = False) -> Any:
    raw = fetch_text(url, refresh=refresh, suffix=".json")
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        # A cached truncated response would poison every later run, so drop it.
        _cache_path(url, ".json").unlink(missing_ok=True)
        raise FetchError(f"{url} did not return valid JSON: {exc}") from exc


def fetch_bytes(url: str, *, refresh: bool = False) -> Path:
    """Download a binary payload and return its cached path.

    Returns a path rather than bytes: survey archives run to gigabytes and are
    parsed by streaming readers, not held in memory.
    """
    path = _cache_path(url, Path(url.split("?")[0]).suffix or ".bin")
    if path.exists() and path.stat().st_size > 0 and not refresh:
        return path

    _throttle(url)
    log.info("downloading %s", url)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    try:
        with requests.get(
            url,
            timeout=settings().http_timeout,
            headers={"User-Agent": settings().user_agent},
            stream=True,
        ) as response:
            response.raise_for_status()
            with tmp.open("wb") as fh:
                for chunk in response.iter_content(chunk_size=1 << 20):
                    fh.write(chunk)
    except requests.RequestException as exc:
        tmp.unlink(missing_ok=True)
        raise FetchError(f"could not download {url}: {exc}") from exc

    if tmp.stat().st_size == 0:
        tmp.unlink(missing_ok=True)
        raise FetchError(f"{url} returned an empty body")

    # Rename only after a complete write, so an interrupted run leaves no
    # zero-byte file that a later run would treat as already downloaded.
    tmp.replace(path)
    return path
