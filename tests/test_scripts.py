from __future__ import annotations

import json
from pathlib import Path

from scripts.sync_specs import document_numbers, requested_documents
from scripts.update_spec_titles import main, parse_documents, parse_titles


def test_parse_titles_from_series_table():
    page = """
    <table>
      <tr class="odd">
        <td width="100">TS <a href="/dynareport/33328.htm">33.328</a></td>
        <td width="500">IP Multimedia Subsystem (IMS) media plane security</td>
        <td width="160">&nbsp;</td>
      </tr>
      <tr class="even">
        <td width="100">TR <a href="/dynareport/33853.htm">33.853</a></td>
        <td width="500">Study on &amp; test</td>
        <td width="160">&nbsp;</td>
      </tr>
    </table>
    """
    specs = parse_titles(page)
    assert specs["33.328"]["type"] == "TS"
    assert specs["33.328"]["title"] == "IP Multimedia Subsystem (IMS) media plane security"
    assert specs["33.853"]["type"] == "TR"
    assert specs["33.853"]["title"] == "Study on & test"


SERIES_33_PAGE = """
<table>
  <tr><td>TS <a href="/dynareport/33117.htm">33.117</a></td>
      <td>Catalogue of general security assurance requirements</td></tr>
  <tr><td>TR <a href="/dynareport/33858.htm">33.858</a></td>
      <td>Study on security aspects of enhanced support of Non-Public Networks</td></tr>
</table>
"""


def test_parse_documents_validates_and_uppercases_suffixes():
    assert parse_documents("33.858, 24.04u,33.858") == ["24.04U", "33.858"]
    assert parse_documents("33.129-1") == ["33.129-1"]

    try:
        parse_documents("33.858; rm -rf /")
    except ValueError as error:
        assert "invalid document number" in str(error)
    else:
        raise AssertionError("expected ValueError")


def test_main_with_documents_refreshes_only_their_series(tmp_path: Path, monkeypatch):
    fetched: list[str] = []

    def fake_fetch(series, timeout, user_agent):
        fetched.append(series)
        return SERIES_33_PAGE

    monkeypatch.setattr("scripts.update_spec_titles.fetch_series", fake_fetch)
    output = tmp_path / "spec_titles.json"

    assert main(["--documents", "33.858", "--output", str(output)]) == 0
    assert fetched == ["33"]

    catalog = json.loads(output.read_text(encoding="utf-8"))
    assert catalog["specs"]["33.858"]["title"].startswith("Study on security aspects")
    assert catalog["specs"]["33.117"]["title"].startswith("Catalogue of general")

    # A requested document the series page does not list is reported.
    assert main(["--documents", "33.999", "--output", str(output)]) == 1


def test_document_numbers_deduplicates_and_skips_unknown(tmp_path: Path):
    static = tmp_path / "static"
    static.mkdir()
    for name in ["33328-h10.pdf", "33328-i00.pdf", "33116-h00 (1).pdf", "notes.txt"]:
        (static / name).write_bytes(b"%PDF-1.4\n")
    assert document_numbers(static) == ["33.116", "33.328"]


def test_requested_documents_validates_and_deduplicates():
    assert requested_documents("33.328, 33.116,33.328") == ["33.116", "33.328"]
    assert requested_documents("33.129-1") == ["33.129-1"]

    try:
        requested_documents("33.328; rm -rf /")
    except ValueError as error:
        assert "invalid document number" in str(error)
    else:
        raise AssertionError("expected ValueError")
