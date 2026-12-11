from __future__ import annotations

import json
import time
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


def make_app(tmp_path: Path, **overrides):
    static, catalog = make_archive(tmp_path)
    config = {
        "STATIC_DIR": str(static),
        "CATALOG_PATH": str(catalog),
        "LOG_FILE": "",
        "START_WATCHER": False,
        "TESTING": True,
    }
    config.update(overrides)
    app = create_app(config)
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
    # Existing keys stay available for API consumers.
    assert status["count"] == 3
    assert status["revision"] == 1
    assert status["catalog"]["count"] == 2
    assert status["releases"] == [17, 18]
    assert status["last_error"] is None

    # Manifest fields are added alongside them.
    assert status["name"] == "Spec Butler"
    assert status["version"] == "0.1.0"
    assert status["health"]["ok"] is True
    assert status["health"]["detail"]
    assert status["data"]["updated_at"] == status["last_scan"]
    assert status["data"]["counts"] == {"pdfs": 3, "specs": 2, "releases": 2}
    assert status["capabilities"] == []
    assert status["links"] == {"home": "/", "search": "/api/search"}

    health = client.get("/healthz")
    assert health.status_code == 200
    assert health.get_json()["status"] == "ok"


def test_status_manifest_lists_fetch_capability_when_configured(tmp_path: Path):
    app, _ = make_app(tmp_path, DOWNLOADER="/bin/true")
    status = app.test_client().get("/api/status").get_json()

    assert status["capabilities"] == [
        {
            "id": "fetch_documents",
            "label": "Fetch documents",
            "method": "POST",
            "path": "/api/fetch",
            "input": "documents",
        }
    ]


def test_status_manifest_reports_index_failure(tmp_path: Path):
    app, _ = make_app(tmp_path)
    app.extensions["spec_index"]._last_error = "OSError: archive unavailable"

    status = app.test_client().get("/api/status").get_json()

    assert status["health"] == {
        "ok": False,
        "detail": "OSError: archive unavailable",
    }
    assert status["last_error"] == "OSError: archive unavailable"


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


def test_fetch_needs_a_downloader(tmp_path: Path):
    app, _ = make_app(tmp_path)
    response = app.test_client().post("/api/fetch", json={"documents": "33.328"})
    assert response.status_code == 503


def test_fetch_rejects_invalid_documents(tmp_path: Path):
    app, _ = make_app(tmp_path, DOWNLOADER="/bin/true")
    response = app.test_client().post(
        "/api/fetch", json={"documents": "33.328; rm -rf /"}
    )
    assert response.status_code == 400
    assert "invalid document" in response.get_json()["error"]


def test_fetch_runs_downloader_and_reports_status(tmp_path: Path):
    downloader = tmp_path / "downloader.py"
    downloader.write_text("import sys\nsys.exit(0)\n")
    app, _ = make_app(
        tmp_path, DOWNLOADER=str(downloader), METADATA_SCRIPT=str(tmp_path / "absent.py")
    )
    client = app.test_client()

    response = client.post("/api/fetch", json={"documents": "33.328, 33.116"})
    assert response.status_code == 202
    assert response.get_json()["documents"] == ["33.116", "33.328"]

    for _ in range(100):
        status = client.get("/api/fetch/status").get_json()
        if status["status"] != "running":
            break
        time.sleep(0.05)

    assert status["status"] == "ok", status
    assert status["error"] is None


def test_fetch_refreshes_titles_for_fetched_documents(tmp_path: Path):
    # Fake downloader: creates the PDF named in the -l document list.
    downloader = tmp_path / "downloader.py"
    downloader.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "docs = Path(args[args.index('-l') + 1]).read_text().split()\n"
        "out = Path(args[args.index('-o') + 1])\n"
        "for doc in docs:\n"
        "    digits = doc.replace('.', '').replace('-', '')\n"
        "    (out / f'{digits}-i00.pdf').write_bytes(b'%PDF-1.4\\n')\n"
    )
    # Fake metadata script: records a title for every --documents entry.
    metadata = tmp_path / "update_titles.py"
    metadata.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "docs = args[args.index('--documents') + 1].split(',')\n"
        "output = Path(args[args.index('--output') + 1])\n"
        "catalog = json.loads(output.read_text()) if output.exists() else {'specs': {}}\n"
        "for doc in docs:\n"
        "    catalog['specs'][doc] = {'type': 'TR', 'number': doc, "
        "'title': 'Fetched title for ' + doc, 'series': doc.split('.')[0]}\n"
        "output.write_text(json.dumps(catalog))\n"
    )
    app, _ = make_app(
        tmp_path, DOWNLOADER=str(downloader), METADATA_SCRIPT=str(metadata)
    )
    client = app.test_client()

    response = client.post("/api/fetch", json={"documents": "33.858"})
    assert response.status_code == 202

    # on_finish runs after the status flips to ok; wait for the rescan.
    spec = None
    for _ in range(200):
        result = client.get("/api/search?q=33.858").get_json()
        if result["specs"]:
            spec = result["specs"][0]
            if spec["title"]:
                break
        time.sleep(0.05)

    assert spec is not None
    assert spec["filename"] == "33858-i00.pdf"
    assert spec["title"] == "Fetched title for 33.858"
