from __future__ import annotations

import json
from pathlib import Path

from spec_metadata import (
    build_entries,
    load_catalog,
    parse_spec_filename,
    parse_version,
    search_entries,
)


def write_pdf(directory: Path, name: str, content: bytes = b"%PDF-1.4\n") -> Path:
    path = directory / name
    path.write_bytes(content)
    return path


def make_catalog(path: Path) -> Path:
    path.write_text(
        json.dumps(
            {
                "generated_at": "2026-01-01T00:00:00+00:00",
                "source": "test",
                "specs": {
                    "33.328": {
                        "type": "TS",
                        "number": "33.328",
                        "title": "IP Multimedia Subsystem (IMS) media plane security",
                    },
                    "33.116": {
                        "type": "TS",
                        "number": "33.116",
                        "title": "Security Assurance Specification (SCAS) for the MME network product class",
                    },
                    "28.541": {
                        "type": "TS",
                        "number": "28.541",
                        "title": "Management and orchestration",
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    return path


def test_parse_spec_filename_variants():
    first = parse_spec_filename("33328-h10.pdf")
    assert first.doc_key == "33.328"
    assert first.release == 17
    assert first.version == "17.1.0"
    assert first.version_tuple == (17, 1, 0)

    duplicate = parse_spec_filename("33116-h00 (1).pdf")
    assert duplicate.doc_key == "33.116"
    assert duplicate.version_code == "h00"

    multipart = parse_spec_filename("33129-1-010.pdf")
    assert multipart.doc_key == "33.129-1"
    assert multipart.release is None

    annex = parse_spec_filename("28541-gh0_AnnexesE_G.pdf")
    assert annex.doc_key == "28.541"
    assert annex.release == 16
    assert annex.version is None


def test_version_mapping():
    assert parse_version("h10") == (17, "17.1.0", (17, 1, 0))
    assert parse_version("ha0") == (17, "17.10.0", (17, 10, 0))
    assert parse_version("if0") == (18, "18.15.0", (18, 15, 0))
    assert parse_version("k41") == (20, "20.4.1", (20, 4, 1))
    assert parse_version("gh0") == (16, None, (16, -1, -1))


def test_index_builds_titles_latest_and_duplicates(tmp_path: Path):
    static = tmp_path / "static"
    static.mkdir()
    for name in [
        "33328-h10.pdf",
        "33328-i00.pdf",
        "33116-h00.pdf",
        "33116-h00 (1).pdf",
        "28541-gh0_AnnexesE_G.pdf",
        "notes.txt",
    ]:
        write_pdf(static, name)

    catalog = load_catalog(make_catalog(tmp_path / "spec_titles.json"))
    entries = build_entries(sorted(static.glob("*.pdf")), catalog)
    by_name = {entry.filename: entry for entry in entries}

    assert len(entries) == 5
    assert by_name["33328-i00.pdf"].latest is True
    assert by_name["33328-h10.pdf"].latest is False
    assert by_name["33116-h00.pdf"].latest is True
    assert by_name["33116-h00 (1).pdf"].duplicate is True
    assert by_name["33116-h00.pdf"].duplicate is False
    assert by_name["28541-gh0_AnnexesE_G.pdf"].title == "Management and orchestration"


def test_search_numeric_title_and_filters(tmp_path: Path):
    static = tmp_path / "static"
    static.mkdir()
    for name in ["33328-h10.pdf", "33328-i00.pdf", "33116-h00.pdf", "33116-h00 (1).pdf"]:
        write_pdf(static, name)

    catalog = load_catalog(make_catalog(tmp_path / "spec_titles.json"))
    entries = build_entries(sorted(static.glob("*.pdf")), catalog)

    numeric = search_entries(entries, "33.328")
    assert {entry.filename for entry in numeric} == {"33328-h10.pdf", "33328-i00.pdf"}

    title = search_entries(entries, "SCAS MME")
    assert any(entry.filename == "33116-h00.pdf" for entry in title)

    latest = search_entries(entries, "", latest_only=True)
    assert {entry.filename for entry in latest} == {"33328-i00.pdf", "33116-h00.pdf"}

    release_17 = search_entries(entries, "", release=17)
    assert all(entry.release == 17 for entry in release_17)
    assert len(release_17) == 3
