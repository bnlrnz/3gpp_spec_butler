from __future__ import annotations

from pathlib import Path

from scripts.sync_specs import document_numbers, requested_documents
from scripts.update_spec_titles import parse_titles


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
