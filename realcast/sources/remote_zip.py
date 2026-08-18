"""Inspect a remote ZIP without downloading it.

A single quarter of Brazil's PNADC is 212 MB. An agent that must download that to
learn a column name cannot run in a loop, and 40 countries of survey discovery
would move tens of gigabytes to read a few headers.

A ZIP stores its table of contents — the *central directory* — at the **end** of
the file. So two small HTTP Range requests are enough to list every member and its
size: one for the tail to find the end-of-central-directory record, one for the
directory itself. For PNADC that is roughly 8 KB instead of 212 MB.

Reading a member's first few lines costs one more bounded Range request against
that member's own offset, decompressing only as much as was fetched. That is enough
for a CSV header, which is what the survey config actually needs.

**Household records never leave this module.** `member_head` exists to read column
*names*, and its callers summarise structure. Microdata rows are individual
households and have no business in a model's context or in a log.
"""

from __future__ import annotations

import io
import logging
import struct
import zlib
from dataclasses import dataclass

import requests

from realcast.config import settings
from realcast.provenance import FETCH_LOG, FetchAttempt
from realcast.sources.cache import FetchError

log = logging.getLogger(__name__)

EOCD_SIG = b"PK\x05\x06"
EOCD64_LOCATOR_SIG = b"PK\x06\x07"
CD_ENTRY_SIG = b"PK\x01\x02"
TAIL_BYTES = 65_536          # enough for the EOCD plus any trailing comment
MAX_HEAD_BYTES = 256 * 1024  # per-member cap when reading a header


@dataclass(frozen=True, slots=True)
class ZipMember:
    name: str
    compressed_size: int
    uncompressed_size: int
    method: int
    header_offset: int

    @property
    def is_dir(self) -> bool:
        return self.name.endswith("/")


def _range(url: str, start: int | None, length: int | None = None, *, suffix: int | None = None) -> bytes:
    """One Range request. `suffix` fetches the last N bytes."""
    if suffix is not None:
        header = f"bytes=-{suffix}"
    elif length is not None:
        header = f"bytes={start}-{start + length - 1}"
    else:
        header = f"bytes={start}-"

    try:
        response = requests.get(
            url,
            headers={"Range": header, "User-Agent": settings().user_agent},
            timeout=settings().http_timeout,
        )
    except requests.RequestException as exc:
        FETCH_LOG.record(FetchAttempt(url=url, outcome="failed", error=f"range {header}: {exc}"))
        raise FetchError(f"range request to {url} failed: {exc}") from exc

    if response.status_code == 200:
        # The server ignored the Range header and sent the whole file. Refuse rather
        # than silently pulling hundreds of megabytes inside an agent loop.
        raise FetchError(
            f"{url} does not honour Range requests (returned 200 for {header}); "
            "inspecting it would require a full download"
        )
    if response.status_code != 206:
        raise FetchError(f"{url} returned {response.status_code} for {header}")

    FETCH_LOG.record(
        FetchAttempt(url=url, outcome="ok", status=206, bytes_=len(response.content),
                     error=f"range {header}")
    )
    return response.content


def list_members(url: str) -> list[ZipMember]:
    """Every member of a remote ZIP, read from its central directory."""
    tail = _range(url, None, suffix=TAIL_BYTES)
    eocd = tail.rfind(EOCD_SIG)
    if eocd < 0:
        raise FetchError(f"{url} has no ZIP end-of-central-directory record in its last {TAIL_BYTES}B")

    cd_size, cd_offset = struct.unpack_from("<II", tail, eocd + 12)

    # ZIP64: the 32-bit fields saturate and the real values live in a separate
    # record the locator points at.
    if cd_offset == 0xFFFFFFFF or cd_size == 0xFFFFFFFF:
        loc = tail.rfind(EOCD64_LOCATOR_SIG)
        if loc < 0:
            raise FetchError(f"{url} looks like ZIP64 but has no locator record")
        (eocd64_offset,) = struct.unpack_from("<Q", tail, loc + 8)
        eocd64 = _range(url, eocd64_offset, 56)
        cd_size, cd_offset = struct.unpack_from("<QQ", eocd64, 40)

    directory = _range(url, cd_offset, cd_size)

    members: list[ZipMember] = []
    pos = 0
    while pos + 46 <= len(directory) and directory[pos : pos + 4] == CD_ENTRY_SIG:
        method = struct.unpack_from("<H", directory, pos + 10)[0]
        csize, usize = struct.unpack_from("<II", directory, pos + 20)
        name_len, extra_len, comment_len = struct.unpack_from("<HHH", directory, pos + 28)
        header_offset = struct.unpack_from("<I", directory, pos + 42)[0]
        name = directory[pos + 46 : pos + 46 + name_len].decode("utf-8", "replace")
        members.append(ZipMember(name, csize, usize, method, header_offset))
        pos += 46 + name_len + extra_len + comment_len

    if not members:
        raise FetchError(f"could not parse any central-directory entry from {url}")
    log.info("listed %d member(s) of %s using %d range request(s)", len(members), url, 2)
    return members


def member_head(url: str, member: ZipMember, *, max_bytes: int = MAX_HEAD_BYTES) -> bytes:
    """Decompress the first bytes of one member, for reading a header row.

    Bounded on both sides: at most `max_bytes` of compressed data is fetched, and
    only what decompresses from it is returned. A truncated tail is expected and
    discarded by the caller, which reads the first line only.
    """
    if member.is_dir:
        return b""

    # The local file header is variable-length; read it to find where data starts.
    local = _range(url, member.header_offset, 30)
    if local[:4] != b"PK\x03\x04":
        raise FetchError(f"member {member.name!r} has no local file header at its recorded offset")
    name_len, extra_len = struct.unpack_from("<HH", local, 26)
    data_offset = member.header_offset + 30 + name_len + extra_len

    want = min(max_bytes, member.compressed_size or max_bytes)
    blob = _range(url, data_offset, want)

    if member.method == 0:          # stored
        return blob
    if member.method == 8:          # deflate
        # Raw deflate stream; a truncated read raises, so decompress what we can.
        decompressor = zlib.decompressobj(-zlib.MAX_WBITS)
        try:
            return decompressor.decompress(blob)
        except zlib.error as exc:
            raise FetchError(f"could not inflate {member.name!r}: {exc}") from exc
    raise FetchError(
        f"member {member.name!r} uses compression method {member.method}, which this "
        "reader does not support (only stored and deflate)"
    )


def first_lines(blob: bytes, count: int = 2) -> list[str]:
    """The first `count` decoded lines of a byte blob, without the partial tail."""
    text = blob.decode("utf-8", "replace")
    lines = text.splitlines()
    # Drop the last line: a bounded read almost always ends mid-line.
    return lines[:count] if len(lines) > count else lines[:-1] or lines[:1]
