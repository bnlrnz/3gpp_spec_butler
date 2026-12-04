from __future__ import annotations

import json
from pathlib import Path

from spec_butler import create_app


def make_archive(tmp_path: Path) -> tuple[Path, Path]:
    static = tmp_path / "static"
    static.mkdir()
    for name in ["33328-h10.pdf", "33328-i00.pdf", "33116-h00.pdf", "readme.txt"]:
        (static / name).write_bytes(b"%PDF-1.4\n")

    catalog = tmp_path / "spec_titles.json"
    catalog.write_text(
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
                },
            }
        ),
        encoding="utf-8",
    )
    return static, catalog


def make_app(tmp_path: Path):
    static, catalog = make_archive(tmp_path)
    app = create_app(
        {
            "STATIC_DIR": str(static),
            "CATALOG_PATH": str(catalog),
            "LOG_FILE": "",
            "START_WATCHER": False,
            "TESTING": True,
        }
    )
    return app, static


def test_home_page(tmp_path: Path):
    app, _ = make_app(tmp_path)
    response = app.test_client().get("/")
    assert response.status_code == 200
    assert b"3GPP Spec Butler" in response.data
    assert "Content-Security-Policy" in response.headers


def test_status_and_health(tmp_path: Path):
    app, _ = make_app(tmp_path)
    client = app.test_client()

    status = client.get("/api/status").get_json()
    assert status["count"] == 3
    assert status["catalog"]["count"] == 2
    assert status["releases"] == [17, 18]

    health = client.get("/healthz")
    assert health.status_code == 200
    assert health.get_json()["status"] == "ok"


def test_numeric_search_latest_and_release_filter(tmp_path: Path):
    app, _ = make_app(tmp_path)
    client = app.test_client()

    result = client.get("/api/search?q=33.328").get_json()
    assert result["count"] == 2
    assert {spec["filename"] for spec in result["specs"]} == {
        "33328-h10.pdf",
        "33328-i00.pdf",
    }

    latest = client.get("/api/search?q=33.328&latest=1").get_json()
    assert latest["count"] == 1
    assert latest["specs"][0]["filename"] == "33328-i00.pdf"

    release_17 = client.get("/api/search?q=33.328&release=17").get_json()
    assert release_17["count"] == 1
    assert release_17["specs"][0]["filename"] == "33328-h10.pdf"


def test_title_search_and_post_compatibility(tmp_path: Path):
    app, _ = make_app(tmp_path)
    client = app.test_client()

    result = client.get("/api/search?q=SCAS%20MME").get_json()
    assert result["count"] == 1
    assert result["specs"][0]["filename"] == "33116-h00.pdf"
    assert result["specs"][0]["title"].startswith("Security Assurance Specification")

    post = client.post("/api/search", json={"search_term": "IMS media"}).get_json()
    assert post["count"] == 2

    legacy = client.post("/filter", json={"search_term": "33.328"}).get_json()
    assert set(legacy) == {"33328-h10.pdf", "33328-i00.pdf"}


def test_scan_picks_up_new_pdfs_without_restart(tmp_path: Path):
    app, static = make_app(tmp_path)
    client = app.test_client()
    assert client.get("/api/status").get_json()["count"] == 3

    (static / "33858-i10.pdf").write_bytes(b"%PDF-1.4\n")
    app.extensions["spec_index"].scan()

    status = client.get("/api/status").get_json()
    assert status["count"] == 4
    result = client.get("/api/search?q=33.858").get_json()
    assert result["count"] == 1
    assert result["specs"][0]["title"] == ""
    assert result["specs"][0]["filename"] == "33858-i10.pdf"
