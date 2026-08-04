"""Artefact store — local directory, optionally mirrored to S3.

The panel is written **atomically**: to a temporary name, then moved into place.
A consumer reading `panel.csv` while a run is halfway through writing it would
otherwise get a truncated file that parses fine and is missing countries.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path

log = logging.getLogger(__name__)


def write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def write_json(path: Path, payload: dict) -> None:
    write_text_atomic(path, json.dumps(payload, indent=2, default=str, sort_keys=False))


def _s3_client():
    import boto3

    return boto3.client("s3")


def _split_uri(uri: str) -> tuple[str, str]:
    rest = uri.removeprefix("s3://").strip("/")
    bucket, _, prefix = rest.partition("/")
    return bucket, prefix


def sync_up(local: Path, uri: str | None) -> int:
    """Upload every file under `local` to `uri`. Returns the count."""
    if not uri or not local.exists():
        return 0
    client, (bucket, prefix) = _s3_client(), _split_uri(uri)
    count = 0
    for path in local.rglob("*"):
        if not path.is_file() or path.name.endswith(".tmp"):
            continue
        key = "/".join(filter(None, [prefix, path.relative_to(local).as_posix()]))
        client.upload_file(str(path), bucket, key)
        count += 1
    log.info("uploaded %d file(s) to %s", count, uri)
    return count


def sync_down(uri: str | None, local: Path) -> int:
    """Download everything under `uri` into `local`. Returns the count.

    Used at the start of a scheduled run to restore the parse cache. Without it
    every run starts cold and re-downloads every survey period ever published.
    """
    if not uri:
        return 0
    client, (bucket, prefix) = _s3_client(), _split_uri(uri)
    local.mkdir(parents=True, exist_ok=True)
    count = 0
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            key = obj["Key"]
            if key.endswith("/"):
                continue
            relative = key[len(prefix) :].lstrip("/") if prefix else key
            destination = local / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            client.download_file(bucket, key, str(destination))
            count += 1
    log.info("restored %d cached file(s) from %s", count, uri)
    return count


def clear(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
