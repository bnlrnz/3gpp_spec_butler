"""Filename metadata and search support for the 3GPP Spec Butler.

The application deliberately does not parse PDF contents.  A document's spec
number, release and version are encoded in the 3GPP archive filename, and the
human-readable title comes from ``data/spec_titles.json``.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import quote

try:  # pragma: no cover - exercised through the dependency installation
    from thefuzz import fuzz
except ImportError:  # pragma: no cover - fallback for metadata-only scripts
    fuzz = None


# 3GPP uses a single letter for the release in archive filenames.
RELEASE_BY_LETTER = {
    "a": 10,
    "b": 11,
    "c": 12,
    "d": 13,
    "e": 14,
    "f": 15,
    "g": 16,
    "h": 17,
    "i": 18,
    "j": 19,
    "k": 20,
}

RELEASE_LABEL = {release: f"Rel-{release}" for release in RELEASE_BY_LETTER.values()}

# Examples:
#   33328-h10.pdf                 -> 33.328, h10
#   33116-h00 (1).pdf             -> 33.116, h00, duplicate
#   33129-1-010.pdf               -> 33.129-1, 010
#   28541-gh0_AnnexesE_G.pdf      -> 28.541, gh0
#   38133-gh0_sB.1-XX.pdf         -> 38.133, gh0
_FILENAME_RE = re.compile(
    r"^(?P<series>\d{2})(?P<doc>\d{2,3})"
    r"(?P<part>-\d+)?"
    r"[-_](?P<version>[0-9A-Za-z]{2,4})"
    r"(?P<rest>.*)\.pdf$",
    re.IGNORECASE,
)

_DUPLICATE_SUFFIX_RE = re.compile(r"\s*\(\d+\)$")


@dataclass(frozen=True)
class SpecName:
    """The metadata encoded in one PDF filename."""

    filename: str
    doc_key: str
    doc_digits: str
    version_code: str
    release: int | None
    version: str | None
    version_tuple: tuple[int, int, int] | None

    @property
    def series(self) -> str:
        return self.doc_key.split(".", 1)[0] if "." in self.doc_key else ""


def parse_version(version_code: str) -> tuple[int | None, str | None, tuple[int, int, int] | None]:
    """Convert a 3GPP version code such as ``h10`` into release/version data.

    ``h10`` means Rel-17 version 17.1.0, while ``ha0`` means 17.10.0.  Codes
    that do not follow the scheme are kept as raw labels and get no sortable
    version tuple.
    """

    code = (version_code or "").strip().lower()
    if not code:
        return None, None, None

    first = code[0]
    if first.isdigit():
        release = int(first)
    else:
        release = RELEASE_BY_LETTER.get(first)

    if release is None:
        return None, None, None
    if release == 0:
        # Draft/pre-release names such as "010" do not belong to a real release.
        return None, None, None

    if len(code) != 3:
        return release, None, (release, -1, -1)

    try:
        major = int(code[1], 16)
        patch = int(code[2], 16)
    except ValueError:
        # Examples such as "gh0" occur in hand-assembled annex files.
        return release, None, (release, -1, -1)

    version = f"{release}.{major}.{patch}"
    return release, version, (release, major, patch)


def parse_spec_filename(filename: str) -> SpecName:
    """Extract spec number, release, and version from a PDF filename."""

    match = _FILENAME_RE.match(filename)
    if match:
        series = match.group("series")
        doc = match.group("doc")
        part = match.group("part") or ""
        version_code = match.group("version").lower()
        doc_key = f"{series}.{doc}{part}"
        release, version, version_tuple = parse_version(version_code)
        return SpecName(
            filename=filename,
            doc_key=doc_key,
            doc_digits=re.sub(r"\D", "", doc_key),
            version_code=version_code,
            release=release,
            version=version,
            version_tuple=version_tuple,
        )

    # Keep unusual PDFs usable even if their names do not follow the archive
    # convention.  They are searchable by filename/title but have no version.
    stem = Path(filename).stem
    return SpecName(
        filename=filename,
        doc_key="",
        doc_digits=re.sub(r"\D", "", stem),
        version_code="",
        release=None,
        version=None,
        version_tuple=None,
    )


@dataclass(frozen=True)
class Catalog:
    specs: dict[str, dict]
    generated_at: str | None
    source: str | None
    error: str | None
    mtime_ns: int | None

    @classmethod
    def empty(cls) -> "Catalog":
        return cls(specs={}, generated_at=None, source=None, error=None, mtime_ns=None)

    @property
    def count(self) -> int:
        return len(self.specs)


def load_catalog(path: Path) -> Catalog:
    """Load ``data/spec_titles.json``.

    Raises ``ValueError`` for malformed JSON so the caller can keep the
    previous catalog instead of silently losing all titles.
    """

    try:
        stat = path.stat()
    except FileNotFoundError:
        return Catalog.empty()

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read metadata catalog {path}: {exc}") from exc

    if not isinstance(data, dict):
        raise ValueError(f"metadata catalog {path} is not a JSON object")

    specs = data.get("specs", {})
    if not isinstance(specs, dict):
        raise ValueError(f"metadata catalog {path} has no 'specs' object")

    return Catalog(
        specs={str(key): value for key, value in specs.items()},
        generated_at=data.get("generated_at"),
        source=data.get("source"),
        error=None,
        mtime_ns=stat.st_mtime_ns,
    )


@dataclass(frozen=True)
class SpecEntry:
    filename: str
    doc_key: str
    doc_digits: str
    doc_number: str
    doc_type: str
    title: str
    release: int | None
    version: str | None
    version_code: str
    version_tuple: tuple[int, int, int] | None
    series: str
    latest: bool
    duplicate: bool
    size: int
    mtime: float

    @property
    def display_title(self) -> str:
        return self.title or self.filename

    @property
    def release_label(self) -> str:
        return RELEASE_LABEL.get(self.release, "") if self.release else ""

    @property
    def version_label(self) -> str:
        return self.version or self.version_code

    @property
    def url(self) -> str:
        return f"/static/{quote(self.filename)}"

    def to_dict(self) -> dict:
        return {
            "filename": self.filename,
            "doc_key": self.doc_key,
            "doc_number": self.doc_number,
            "doc_type": self.doc_type,
            "title": self.title,
            "display_title": self.display_title,
            "release": self.release,
            "release_label": self.release_label,
            "version": self.version,
            "version_label": self.version_label,
            "version_code": self.version_code,
            "series": self.series,
            "latest": self.latest,
            "duplicate": self.duplicate,
            "size": self.size,
            "mtime": self.mtime,
            "url": self.url,
        }


def build_entries(paths: Iterable[Path], catalog: Catalog) -> list[SpecEntry]:
    """Build a sorted, version-aware index from PDF paths and a catalog."""

    entries: list[SpecEntry] = []
    for path in paths:
        try:
            stat = path.stat()
        except OSError:
            continue

        name = parse_spec_filename(path.name)
        metadata = catalog.specs.get(name.doc_key, {})
        if isinstance(metadata, str):
            metadata = {"title": metadata}
        if not isinstance(metadata, dict):
            metadata = {}

        title = str(metadata.get("title") or "").strip()
        doc_type = str(metadata.get("type") or "").strip()
        doc_number = (
            f"{doc_type} {name.doc_key}".strip()
            if name.doc_key
            else path.name
        )

        entries.append(
            SpecEntry(
                filename=path.name,
                doc_key=name.doc_key,
                doc_digits=name.doc_digits,
                doc_number=doc_number,
                doc_type=doc_type,
                title=title,
                release=name.release,
                version=name.version,
                version_code=name.version_code,
                version_tuple=name.version_tuple,
                series=name.series,
                latest=False,
                duplicate=False,
                size=stat.st_size,
                mtime=stat.st_mtime,
            )
        )

    return mark_versions(entries)


def _duplicate_rank(filename: str) -> int:
    stem = Path(filename).stem
    return 1 if _DUPLICATE_SUFFIX_RE.search(stem) else 0


def mark_versions(entries: list[SpecEntry]) -> list[SpecEntry]:
    """Mark duplicate files and the latest version of each document."""

    groups: dict[str, list[SpecEntry]] = defaultdict(list)
    for entry in entries:
        groups[entry.doc_key or entry.filename].append(entry)

    marked: list[SpecEntry] = []
    for group in groups.values():
        by_version: dict[str, list[SpecEntry]] = defaultdict(list)
        for entry in group:
            if entry.version_code:
                by_version[entry.version_code].append(entry)

        duplicate_names: set[str] = set()
        for same_version in by_version.values():
            if len(same_version) < 2:
                continue
            canonical = min(
                same_version, key=lambda item: (_duplicate_rank(item.filename), item.filename)
            )
            duplicate_names.update(
                item.filename for item in same_version if item.filename != canonical.filename
            )

        versioned = [entry for entry in group if entry.version_tuple is not None]
        latest_names: set[str] = set()
        if versioned:
            newest = max(entry.version_tuple for entry in versioned if entry.version_tuple)
            candidates = [entry for entry in group if entry.version_tuple == newest]
            canonical_candidates = [
                entry for entry in candidates if entry.filename not in duplicate_names
            ]
            winner = min(
                canonical_candidates or candidates,
                key=lambda item: (_duplicate_rank(item.filename), item.filename),
            )
            latest_names.add(winner.filename)
        elif group[0].doc_key:
            winner = min(
                group, key=lambda item: (_duplicate_rank(item.filename), item.filename)
            )
            latest_names.add(winner.filename)

        for entry in group:
            marked.append(
                replace(
                    entry,
                    duplicate=entry.filename in duplicate_names,
                    latest=entry.filename in latest_names,
                )
            )

    return sorted(marked, key=_entry_sort_key)


def _entry_sort_key(entry: SpecEntry) -> tuple:
    version = entry.version_tuple or (-1, -1, -1)
    return (
        entry.doc_key or "~",
        -version[0],
        -version[1],
        -version[2],
        _duplicate_rank(entry.filename),
        entry.filename,
    )


def _fuzzy_score(query: str, text: str) -> float:
    if not query or not text:
        return 0.0
    if fuzz is not None:
        return max(fuzz.WRatio(query, text), fuzz.token_set_ratio(query, text))
    return SequenceMatcher(None, query.lower(), text.lower()).ratio() * 100


def _numeric_like(query: str) -> bool:
    """True for a number or an archive-style name ending in a version code."""

    if not re.search(r"\d", query):
        return False
    if not re.search(r"[A-Za-z]", query):
        return True
    return bool(re.search(r"[A-Za-z]\d{2}$", query.strip()))


def score_entry(entry: SpecEntry, query: str) -> float:
    """Score one entry against a query.  Higher is better."""

    query = query.strip()
    if not query:
        return 1.0

    query_lower = query.lower()
    query_digits = re.sub(r"\D", "", query)
    query_compact = re.sub(r"[\s.\-_/]", "", query_lower)
    numeric_query = _numeric_like(query)

    if numeric_query and query_digits:
        if query_digits == entry.doc_digits:
            return 130.0
        if query_digits in entry.doc_digits:
            return 120.0
    if query_compact and query_compact in re.sub(r"[\s.\-_/]", "", entry.filename.lower()):
        return 110.0
    if query_lower in entry.title.lower():
        return 105.0
    if query_lower in entry.doc_number.lower():
        return 100.0
    if query_lower in entry.filename.lower():
        return 95.0

    if numeric_query:
        # Do not fuzzy-match a number against arbitrary title words.  Keep
        # fuzzy numeric matches below the primary cutoff so that a typo only
        # falls back when there is no exact/compact match at all.
        fuzzy = max(
            _fuzzy_score(query_digits, entry.doc_digits),
            _fuzzy_score(query, entry.filename) * 0.9,
        )
        return min(fuzzy, 80.0)

    title_score = _fuzzy_score(query, entry.title)
    doc_score = _fuzzy_score(query, entry.doc_number)
    filename_score = _fuzzy_score(query, entry.filename) * 0.9
    return max(title_score, doc_score, filename_score)


def search_entries(
    entries: Iterable[SpecEntry],
    query: str = "",
    *,
    latest_only: bool = False,
    release: int | None = None,
    cutoff: float = 70.0,
) -> list[SpecEntry]:
    """Filter and rank entries for the HTTP API."""

    selected = list(entries)
    if release is not None:
        selected = [entry for entry in selected if entry.release == release]
    if latest_only:
        selected = [entry for entry in selected if entry.latest]

    query = (query or "").strip()
    if not query:
        return sorted(selected, key=_entry_sort_key)

    query_digits = re.sub(r"\D", "", query)
    numeric_query = _numeric_like(query)
    effective_cutoff = max(cutoff, 85.0) if numeric_query and len(query_digits) >= 4 else cutoff

    scored = [
        (score_entry(entry, query), entry)
        for entry in selected
    ]
    filtered = [item for item in scored if item[0] >= effective_cutoff]
    if not filtered and numeric_query:
        # Exact/compact matches are preferred, but a typo should still find
        # something useful.  Keep the fallback short so it stays useful.
        filtered = sorted(
            (item for item in scored if item[0] >= cutoff),
            key=lambda item: -item[0],
        )[:20]
    scored = filtered
    scored.sort(
        key=lambda item: (
            -item[0],
            item[1].doc_key or "~",
            -((item[1].version_tuple or (-1, -1, -1))[0]),
            -((item[1].version_tuple or (-1, -1, -1))[1]),
            -((item[1].version_tuple or (-1, -1, -1))[2]),
            _duplicate_rank(item[1].filename),
            item[1].filename,
        )
    )
    return [entry for _, entry in scored]
