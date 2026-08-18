"""Reading survey microdata off disk, whatever shape it arrives in.

Statistical offices ship whatever their internal tooling produces: fixed-width
with a separate layout document, Stata, SPSS, CSV inside a zip, occasionally
Parquet. Only the columns the config names are read — these files run to gigabytes
and a full parse of 300 unused columns is the difference between seconds and
hours per period.

`pyreadstat` and `pyarrow` are optional extras. If a config asks for a format
whose reader is not installed, the error names the extra to install rather than
surfacing as a bare ImportError three frames deep.
"""

from __future__ import annotations

import logging
import zipfile
from pathlib import Path
from typing import IO

import pandas as pd

from realcast.schemas import SurveySpec

log = logging.getLogger(__name__)


class MissingReader(RuntimeError):
    """A format's reader is not installed."""


def load(path: Path, spec: SurveySpec, *, columns: list[str] | None = None) -> pd.DataFrame:
    """Read one survey file into a frame, keeping only the needed columns."""
    wanted = columns or needed_columns(spec)

    if path.suffix.lower() == ".zip":
        return _from_zip(path, spec, wanted)

    with path.open("rb") as handle:
        return _dispatch(handle, path, spec, wanted)


def needed_columns(spec: SurveySpec) -> list[str]:
    """Every column the pipeline will actually touch."""
    cols = [spec.value_column, spec.weight_column, *spec.demographic_columns]
    cols += [c.strip() for c in spec.date_column.split(",") if c.strip()]
    return [c for c in dict.fromkeys(cols) if c]


def _from_zip(path: Path, spec: SurveySpec, wanted: list[str]) -> pd.DataFrame:
    with zipfile.ZipFile(path) as archive:
        members = [n for n in archive.namelist() if not n.endswith("/")]
        if not members:
            raise ValueError(f"{path} is an empty archive")
        # Take the largest member: microdata archives commonly bundle the data
        # file alongside small READMEs and dictionaries.
        target = max(members, key=lambda n: archive.getinfo(n).file_size)
        log.debug("reading %s from %s", target, path.name)

        if spec.file_format == "spss":
            # pyreadstat reads from a filesystem path, not a file object, so an
            # SPSS member has to be materialised first. Extracted beside the
            # archive in the cache rather than into a temp dir, so a re-run reuses
            # it instead of unpacking gigabytes again.
            extracted = path.parent / f"{path.stem}__{Path(target).name}"
            if not extracted.exists() or extracted.stat().st_size == 0:
                with archive.open(target) as src, extracted.open("wb") as dst:
                    while chunk := src.read(1 << 20):
                        dst.write(chunk)
            return _read_spss(extracted, wanted)

        with archive.open(target) as handle:
            return _dispatch(handle, Path(target), spec, wanted)


def _dispatch(handle: IO[bytes], name: Path, spec: SurveySpec, wanted: list[str]) -> pd.DataFrame:
    fmt = spec.file_format
    if fmt == "csv":
        return _read_csv(handle, wanted)
    if fmt == "fixed_width":
        return _read_fixed_width(handle, spec, wanted)
    if fmt == "stata":
        return _read_stata(handle, wanted)
    if fmt == "spss":
        return _read_spss(name, wanted)
    if fmt == "parquet":
        return _read_parquet(handle, wanted)
    raise ValueError(f"unsupported survey file_format {fmt!r}")  # pragma: no cover


def _sniff_separator(handle: IO[bytes]) -> str:
    """Guess the delimiter from the header line.

    Assuming a comma is wrong far more often than it looks: semicolons are the
    norm across Latin America and continental Europe, where the comma is the
    decimal mark. Argentina's EPH is semicolon-delimited, and read with the
    default the whole header parses as a single column named
    `CODUSU;"ANO4";"TRIMESTRE";...` — every configured column then reads as
    missing, which is a confusing way to say "wrong separator".
    """
    first = handle.readline()
    handle.seek(0)
    if isinstance(first, bytes):
        first = first.decode("utf-8", errors="replace")
    # Most fields wins. Ties go to the comma, which is the safer default.
    return max((";", "\t", "|", ","), key=lambda candidate: first.count(candidate))


def _read_csv(handle: IO[bytes], wanted: list[str]) -> pd.DataFrame:
    # Read the header alone first: asking for a column that is not there raises a
    # ValueError from pandas naming only the missing name, with no clue what *was*
    # available. Checking first lets the error list the real columns.
    separator = _sniff_separator(handle)
    head = pd.read_csv(handle, nrows=0, sep=separator)
    handle.seek(0)
    present = [c for c in wanted if c in head.columns]
    _warn_missing(wanted, head.columns, "CSV")
    return pd.read_csv(
        handle, usecols=present or None, sep=separator, low_memory=False
    )


def _read_fixed_width(handle: IO[bytes], spec: SurveySpec, wanted: list[str]) -> pd.DataFrame:
    if not spec.column_spec:
        raise ValueError(
            f"survey {spec.name!r} is fixed_width but declares no column_spec; "
            "fixed-width files carry no header, so positions must be given explicitly"
        )
    chosen = {k: v for k, v in spec.column_spec.items() if k in wanted} or spec.column_spec
    # column_spec is (start, width) 1-indexed as printed in layout documents;
    # pandas wants 0-indexed half-open (start, end).
    colspecs = [(int(start) - 1, int(start) - 1 + int(width)) for start, width in chosen.values()]
    return pd.read_fwf(handle, colspecs=colspecs, names=list(chosen), dtype=str)


def _read_stata(handle: IO[bytes], wanted: list[str]) -> pd.DataFrame:
    try:
        with pd.io.stata.StataReader(handle) as reader:
            available = set(reader.varlist)
    except Exception:  # noqa: BLE001 - fall back to a full read if probing fails
        handle.seek(0)
        return pd.read_stata(handle, convert_categoricals=False)
    handle.seek(0)
    present = [c for c in wanted if c in available]
    _warn_missing(wanted, available, "Stata")
    return pd.read_stata(handle, columns=present or None, convert_categoricals=False)


def _read_spss(name: Path, wanted: list[str]) -> pd.DataFrame:
    try:
        import pyreadstat
    except ImportError as exc:
        raise MissingReader(
            "reading SPSS microdata needs pyreadstat: pip install 'realcast[microdata]'"
        ) from exc
    # pyreadstat needs a real path, so an SPSS file inside a zip must be
    # extracted first; callers pass an already-extracted path.
    frame, _ = pyreadstat.read_sav(str(name), usecols=wanted or None)
    return frame


def _read_parquet(handle: IO[bytes], wanted: list[str]) -> pd.DataFrame:
    try:
        import pyarrow  # noqa: F401
    except ImportError as exc:
        raise MissingReader(
            "reading Parquet microdata needs pyarrow: pip install 'realcast[microdata]'"
        ) from exc
    return pd.read_parquet(handle, columns=wanted or None)


def _warn_missing(wanted: list[str], available, fmt: str) -> None:
    """Warn about columns this file lacks — and raise when it has none of them.

    Some columns going missing is ordinary: layouts drift between vintages, and a
    survey pooled across years will lack a demographic column in its earliest
    files. Every configured column going missing is not drift, it is the wrong
    file, the wrong layout, or the wrong separator — and warning about that
    produces an empty frame, which reads downstream as a country with no survey
    data rather than as a broken config. Argentina found this the expensive way.
    """
    columns = list(available)
    missing = [c for c in wanted if c not in set(columns)]
    if not missing:
        return
    if wanted and len(missing) == len(wanted):
        raise ValueError(
            f"{fmt} file has none of the configured columns ({', '.join(wanted)}). "
            f"It carries {len(columns)} column(s): {', '.join(map(str, columns[:15]))}. "
            "That usually means the wrong file, the wrong layout, or — if the column "
            "names above look like one long run of joined names — the wrong delimiter."
        )
    log.warning(
        "%s file is missing configured column(s) %s; available: %s",
        fmt,
        ", ".join(missing),
        ", ".join(map(str, columns[:25])),
    )
