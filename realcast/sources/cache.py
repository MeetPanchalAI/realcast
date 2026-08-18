"""Cached, rate-limited, retrying HTTP.

The scheduled build runs daily against public statistical APIs. Most days nothing
has changed, so every response is cached on disk keyed by URL. On SageMaker the
cache is synced to S3 (`REALCAST_S3_STATE`) between runs — without that, each run
re-downloads everything and a survey backfill that should take seconds takes hours.

**Retries are deterministic.** Backoff is exponential with jitter derived from a
hash of the URL and attempt number, not from an RNG. Randomised jitter would make
a rerun take a different amount of time and, more importantly, would put a source
of non-determinism into a pipeline whose reproducibility guarantee is exact. The
jitter still does its actual job — spreading concurrent retries so they do not
re-collide — because different URLs get different offsets.

**Failures are loud.** A source returning 404 because a code changed must raise,
not return an empty frame: an empty frame propagates as "this country has no
recent data", which is indistinguishable from a genuine publication lag.

Every attempt — cache hit, success, retry, and failure — is recorded in
`realcast.provenance.FETCH_LOG` and archived with the outputs.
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
from realcast.provenance import FETCH_LOG, FetchAttempt

log = logging.getLogger(__name__)

_last_request_at: dict[str, float] = {}

# Transient by nature: worth retrying. Everything else (400, 401, 403, 404) is a
# problem with the request itself, and retrying it just wastes the rate limit.
RETRYABLE_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504, 509, 522, 524})
MAX_ATTEMPTS = 4
BASE_BACKOFF_SECONDS = 1.5
MAX_BACKOFF_SECONDS = 60.0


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


def _deterministic_jitter(url: str, attempt: int) -> float:
    """A stable per-(url, attempt) offset in [0, 1). Same input, same wait."""
    seed = hashlib.sha256(f"{url}#{attempt}".encode()).digest()
    return int.from_bytes(seed[:4], "big") / 0xFFFFFFFF


def _backoff_seconds(url: str, attempt: int, retry_after: str | None) -> float:
    """How long to wait before the next attempt.

    An explicit `Retry-After` from the server wins: it is the one party that knows
    when its own rate limit resets, and ignoring it in favour of a guess is how a
    client turns one 429 into several.
    """
    if retry_after:
        try:
            return min(float(retry_after), MAX_BACKOFF_SECONDS)
        except ValueError:
            pass  # may be an HTTP-date; fall through to exponential backoff
    delay = BASE_BACKOFF_SECONDS * (2 ** (attempt - 1))
    return min(delay + _deterministic_jitter(url, attempt), MAX_BACKOFF_SECONDS)


def _request(url: str, *, stream: bool = False) -> requests.Response:
    """GET with throttling, bounded retries, and full attempt logging."""
    last_error = ""
    last_status: int | None = None

    for attempt in range(1, MAX_ATTEMPTS + 1):
        _throttle(url)
        started = time.monotonic()
        try:
            response = requests.get(
                url,
                timeout=settings().http_timeout,
                headers={"User-Agent": settings().user_agent},
                stream=stream,
            )
            elapsed = time.monotonic() - started
            last_status = response.status_code

            if response.status_code in RETRYABLE_STATUS and attempt < MAX_ATTEMPTS:
                wait = _backoff_seconds(url, attempt, response.headers.get("Retry-After"))
                FETCH_LOG.record(
                    FetchAttempt(
                        url=url,
                        outcome="retry",
                        status=response.status_code,
                        attempt=attempt,
                        seconds=elapsed,
                        error=f"HTTP {response.status_code}, waiting {wait:.1f}s",
                    )
                )
                log.warning(
                    "%s returned %d (attempt %d/%d); retrying in %.1fs",
                    url,
                    response.status_code,
                    attempt,
                    MAX_ATTEMPTS,
                    wait,
                )
                response.close()
                time.sleep(wait)
                continue

            response.raise_for_status()
            FETCH_LOG.record(
                FetchAttempt(
                    url=url,
                    outcome="ok",
                    status=response.status_code,
                    attempt=attempt,
                    seconds=elapsed,
                    bytes_=len(response.content) if not stream else 0,
                )
            )
            return response

        except (requests.Timeout, requests.ConnectionError) as exc:
            elapsed = time.monotonic() - started
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt < MAX_ATTEMPTS:
                wait = _backoff_seconds(url, attempt, None)
                FETCH_LOG.record(
                    FetchAttempt(
                        url=url, outcome="retry", attempt=attempt,
                        seconds=elapsed, error=f"{last_error}, waiting {wait:.1f}s",
                    )
                )
                log.warning("%s failed (%s); retrying in %.1fs", url, last_error, wait)
                time.sleep(wait)
                continue
        except requests.RequestException as exc:
            # Non-retryable HTTP error (4xx). Fail immediately rather than
            # spending the rate limit on a request that cannot succeed.
            last_error = f"{type(exc).__name__}: {exc}"
            last_status = getattr(getattr(exc, "response", None), "status_code", None)
            break

    FETCH_LOG.record(
        FetchAttempt(
            url=url, outcome="failed", status=last_status,
            attempt=MAX_ATTEMPTS, error=last_error or f"HTTP {last_status}",
        )
    )
    raise FetchError(f"could not fetch {url} after {MAX_ATTEMPTS} attempt(s): {last_error}")


def fetch_text(url: str, *, refresh: bool = False, suffix: str = ".txt") -> str:
    """GET `url` as text, through the on-disk cache."""
    path = _cache_path(url, suffix)
    if path.exists() and not refresh:
        FETCH_LOG.record(
            FetchAttempt(url=url, outcome="cache_hit", bytes_=path.stat().st_size)
        )
        return path.read_text(encoding="utf-8", errors="replace")

    response = _request(url)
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


def fetch_json_with_headers(url: str, *, refresh: bool = False) -> tuple[Any, dict[str, str]]:
    """Like `fetch_json`, but also returns the response headers.

    Needed because the World Bank reports its release date (`lastupdated`) in the
    payload's metadata block, and some sources use headers — a vintage that is not
    read is a vintage that cannot be recorded.
    """
    header_path = _cache_path(url, ".headers.json")
    payload = fetch_json(url, refresh=refresh)
    if header_path.exists() and not refresh:
        try:
            return payload, json.loads(header_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return payload, {}


def is_cached(url: str) -> bool:
    """True when `fetch_bytes` would return without touching the network.

    Lets a caller budget *new* downloads without penalising a warm cache — the
    same question `fetch_bytes` asks itself, asked without the side effect.
    """
    path = _cache_path(url, Path(url.split("?")[0]).suffix or ".bin")
    return path.exists() and path.stat().st_size > 0


def head_bytes(url: str, *, n: int = 512, refresh: bool = False) -> tuple[int, str, bytes]:
    """Fetch the first `n` bytes of a URL. Returns (status, content_type, body).

    Exists for one job: deciding whether a URL is a real file without downloading
    it. A plain status check is not enough, because a soft-404 publisher answers a
    missing file with `200 OK` and an HTML error page — INDEC serves a ~7KB
    homepage for every path that does not resolve. The caller needs the
    content-type and the leading bytes to tell a file from an apology.

    Cached and logged like any other fetch, so a probe leaves the same audit trail
    as a download.
    """
    cache = _cache_path(url, ".probe.json")
    if cache.exists() and not refresh:
        saved = json.loads(cache.read_text(encoding="utf-8"))
        FETCH_LOG.record(FetchAttempt(url=url, outcome="cache_hit", status=saved["status"]))
        return saved["status"], saved["content_type"], bytes.fromhex(saved["head"])

    _throttle(url)
    started = time.monotonic()
    try:
        response = requests.get(
            url,
            timeout=settings().http_timeout,
            headers={"User-Agent": settings().user_agent, "Range": f"bytes=0-{n - 1}"},
            stream=True,
        )
        body = next(response.iter_content(chunk_size=n), b"") or b""
        response.close()
        status = response.status_code
        content_type = response.headers.get("content-type", "")
    except requests.RequestException as exc:
        FETCH_LOG.record(
            FetchAttempt(url=url, outcome="failed", seconds=time.monotonic() - started,
                         error=f"{type(exc).__name__}: {exc}")
        )
        return 0, "", b""

    FETCH_LOG.record(
        FetchAttempt(url=url, outcome="ok", status=status,
                     seconds=time.monotonic() - started, bytes_=len(body))
    )
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(
        json.dumps({"status": status, "content_type": content_type, "head": body.hex()}),
        encoding="utf-8",
    )
    return status, content_type, body


def fetch_bytes(url: str, *, refresh: bool = False) -> Path:
    """Download a binary payload and return its cached path.

    Returns a path rather than bytes: survey archives run to gigabytes and are
    parsed by streaming readers, not held in memory.
    """
    path = _cache_path(url, Path(url.split("?")[0]).suffix or ".bin")
    if path.exists() and path.stat().st_size > 0 and not refresh:
        FETCH_LOG.record(
            FetchAttempt(url=url, outcome="cache_hit", bytes_=path.stat().st_size)
        )
        return path

    log.info("downloading %s", url)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    written = 0
    with _request(url, stream=True) as response:
        try:
            with tmp.open("wb") as fh:
                for chunk in response.iter_content(chunk_size=1 << 20):
                    written += fh.write(chunk)
        except requests.RequestException as exc:
            tmp.unlink(missing_ok=True)
            raise FetchError(f"download of {url} failed mid-stream: {exc}") from exc

    if written == 0:
        tmp.unlink(missing_ok=True)
        raise FetchError(f"{url} returned an empty body")

    # Rename only after a complete write, so an interrupted run leaves no
    # zero-byte file that a later run would treat as already downloaded.
    tmp.replace(path)
    FETCH_LOG.record(FetchAttempt(url=url, outcome="ok", bytes_=written))
    return path
