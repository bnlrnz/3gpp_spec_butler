"""Flask front end for a local 3GPP specification archive."""

from __future__ import annotations

import atexit
import logging
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, render_template, request

from spec_metadata import (
    Catalog,
    SpecEntry,
    build_entries,
    load_catalog,
    search_entries,
)

BASE_DIR = Path(__file__).resolve().parent
LOGGER = logging.getLogger("spec_butler")
_LOG_CONFIGURED = False

APP_NAME = "Spec Butler"
APP_VERSION = "0.1.0"


def _configure_logging(log_file: str) -> None:
    global _LOG_CONFIGURED
    if _LOG_CONFIGURED:
        return

    level = os.environ.get("SPEC_BUTLER_LOG_LEVEL", "INFO").upper()
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")

    if log_file:
        path = Path(log_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        handler: logging.Handler = RotatingFileHandler(
            path, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
        )
    else:
        handler = logging.StreamHandler()

    handler.setFormatter(formatter)
    root = logging.getLogger()
    root.setLevel(getattr(logging, level, logging.INFO))
    root.addHandler(handler)
    _LOG_CONFIGURED = True


class SpecIndex:
    """Thread-safe, hot-reloading index of PDF files in one directory."""

    def __init__(
        self,
        static_dir: Path,
        catalog_path: Path,
        *,
        scan_interval: float = 5.0,
    ) -> None:
        self.static_dir = Path(static_dir)
        self.catalog_path = Path(catalog_path)
        self.scan_interval = max(float(scan_interval), 0.5)

        self._lock = threading.RLock()
        self._specs: tuple[SpecEntry, ...] = ()
        self._signature: tuple | None = None
        self._catalog_mtime: int | None = None
        self._catalog: Catalog = Catalog.empty()
        self._catalog_error: str | None = None
        self._last_scan: float | None = None
        self._scan_count = 0
        self._revision = 0
        self._scanning = False
        self._last_error: str | None = None

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def scan(self) -> None:
        """Rescan the directory and reload the catalog if it changed."""

        with self._lock:
            self._scanning = True

        try:
            self._refresh_catalog()
            paths = self._discover()
            signature = tuple(
                (path.name, stat.st_mtime_ns, stat.st_size)
                for path in paths
                for stat in [self._safe_stat(path)]
                if stat is not None
            )
            catalog_mtime = self._catalog.mtime_ns

            with self._lock:
                unchanged = (
                    signature == self._signature
                    and catalog_mtime == self._catalog_mtime
                    and self._signature is not None
                )
            if unchanged:
                return

            entries = build_entries(paths, self._catalog)
            with self._lock:
                self._specs = tuple(entries)
                self._signature = signature
                self._catalog_mtime = catalog_mtime
                self._revision += 1
                self._last_error = None
            LOGGER.info(
                "Indexed %d PDFs (%d catalog titles, revision %d)",
                len(entries),
                self._catalog.count,
                self._revision,
            )
        except Exception as exc:  # keep serving the previous snapshot
            with self._lock:
                self._last_error = f"{type(exc).__name__}: {exc}"
            LOGGER.exception("Index scan failed")
        finally:
            with self._lock:
                self._scanning = False
                self._last_scan = time.time()
                self._scan_count += 1

    def _safe_stat(self, path: Path):
        try:
            return path.stat()
        except OSError:
            return None

    def _discover(self) -> list[Path]:
        if not self.static_dir.is_dir():
            return []
        return sorted(
            path
            for path in self.static_dir.iterdir()
            if path.is_file() and path.suffix.lower() == ".pdf" and not path.name.startswith(".")
        )

    def _refresh_catalog(self) -> None:
        try:
            mtime = self.catalog_path.stat().st_mtime_ns
        except FileNotFoundError:
            mtime = None

        with self._lock:
            needs_reload = mtime != self._catalog_mtime
        if not needs_reload:
            return

        try:
            catalog = load_catalog(self.catalog_path)
        except ValueError as exc:
            with self._lock:
                self._catalog_error = str(exc)
            LOGGER.warning("Could not load metadata catalog: %s", exc)
            return

        with self._lock:
            self._catalog = catalog
            self._catalog_mtime = catalog.mtime_ns
            self._catalog_error = None
        if catalog.generated_at:
            LOGGER.info(
                "Loaded %d titles from metadata catalog generated at %s",
                catalog.count,
                catalog.generated_at,
            )

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(
            target=self._watch,
            name="spec-butler-watcher",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2)

    def _watch(self) -> None:
        while not self._stop_event.wait(self.scan_interval):
            self.scan()

    def snapshot(self) -> tuple[SpecEntry, ...]:
        with self._lock:
            return self._specs

    def search(
        self,
        query: str = "",
        *,
        latest_only: bool = False,
        release: int | None = None,
    ) -> list[SpecEntry]:
        with self._lock:
            specs = self._specs
        return search_entries(
            specs,
            query,
            latest_only=latest_only,
            release=release,
        )

    def status(self) -> dict[str, Any]:
        with self._lock:
            specs = self._specs
            last_scan = self._last_scan
            spec_keys = {entry.doc_key for entry in specs if entry.doc_key}
            status = {
                "count": len(specs),
                "pdf_count": len(specs),
                "spec_count": len(spec_keys),
                "scan_count": self._scan_count,
                "scanning": self._scanning,
                "scan_interval": self.scan_interval,
                "last_scan_epoch": last_scan,
                "last_scan": (
                    datetime.fromtimestamp(last_scan, tz=timezone.utc).isoformat()
                    if last_scan
                    else None
                ),
                "revision": self._revision,
                "last_error": self._last_error,
                "static_dir": str(self.static_dir),
                "catalog": {
                    "path": str(self.catalog_path),
                    "count": self._catalog.count,
                    "generated_at": self._catalog.generated_at,
                    "source": self._catalog.source,
                    "error": self._catalog_error,
                },
                "releases": sorted(
                    {entry.release for entry in specs if entry.release is not None}
                ),
                "series": sorted({entry.series for entry in specs if entry.series}),
            }
        return status


class FetchError(Exception):
    """A fetch request cannot be accepted."""


class FetchBusy(FetchError):
    """Another fetch is already running."""


class FetchManager:
    """Run the external downloader for explicit document numbers in the background."""

    DOCUMENT_RE = re.compile(r"^\d{2}\.\d{3}(-\d+)?$")

    def __init__(
        self,
        static_dir: Path,
        downloader: str,
        releases: str,
        sync_script: Path,
        *,
        timeout: float = 3600,
        on_finish: Any = None,
    ) -> None:
        self.static_dir = Path(static_dir)
        self.downloader = str(downloader or "")
        self.releases = str(releases or "")
        self.sync_script = Path(sync_script)
        self.timeout = timeout
        self.on_finish = on_finish

        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._status: dict[str, Any] = {
            "status": "idle",
            "documents": [],
            "started": None,
            "finished": None,
            "output": "",
            "error": None,
        }

    @property
    def configured(self) -> bool:
        return bool(self.downloader)

    def status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._status)

    def start(self, documents: list[str]) -> dict[str, Any]:
        if not self.configured:
            raise FetchError("no downloader configured (set SPEC_DOWNLOADER)")
        numbers = sorted({str(number).strip() for number in documents if str(number).strip()})
        if not numbers:
            raise FetchError("no document numbers given")
        invalid = [number for number in numbers if not self.DOCUMENT_RE.match(number)]
        if invalid:
            raise FetchError(f"invalid document number(s): {', '.join(invalid)}")

        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise FetchBusy("a fetch is already running")
            self._status = {
                "status": "running",
                "documents": numbers,
                "started": datetime.now(timezone.utc).isoformat(),
                "finished": None,
                "output": "",
                "error": None,
            }
            self._thread = threading.Thread(
                target=self._run, args=(numbers,), daemon=True
            )
            self._thread.start()
        return self.status()

    def _run(self, documents: list[str]) -> None:
        command = [
            sys.executable,
            str(self.sync_script),
            "--downloader",
            self.downloader,
            "--static",
            str(self.static_dir),
            "--documents",
            ",".join(documents),
        ]
        if self.releases.strip():
            command.extend(["--releases", self.releases])

        status = "failed"
        output = ""
        error: str | None = None
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=self.timeout,
            )
            output = (completed.stdout + completed.stderr)[-4000:]
            if completed.returncode == 0:
                status = "ok"
            else:
                error = f"sync exited with {completed.returncode}"
        except subprocess.TimeoutExpired:
            error = f"fetch timed out after {self.timeout:g}s"
        except OSError as exc:
            error = str(exc)

        with self._lock:
            self._status.update(
                status=status,
                finished=datetime.now(timezone.utc).isoformat(),
                output=output,
                error=error,
            )
        if status == "ok" and self.on_finish is not None:
            self.on_finish(documents)


def _as_bool(value: Any) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _as_release(value: Any) -> int | None:
    if value is None or value == "" or str(value).lower() == "all":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _search_request(index: SpecIndex) -> dict[str, Any]:
    if request.method == "POST":
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            payload = {}
        query = payload.get("query", payload.get("search_term", ""))
        latest_only = _as_bool(payload.get("latest_only", payload.get("latest", False)))
        release = _as_release(payload.get("release"))
    else:
        query = request.args.get("q", request.args.get("search_input", ""))
        latest_only = _as_bool(request.args.get("latest", "0"))
        release = _as_release(request.args.get("release"))

    query = str(query or "").strip()[:200]
    results = index.search(query, latest_only=latest_only, release=release)
    status = index.status()
    return {
        "query": query,
        "count": len(results),
        "total": status["count"],
        "latest_only": latest_only,
        "release": release,
        "specs": [entry.to_dict() for entry in results],
        "status": status,
    }


def _status_manifest(index_status: dict[str, Any], fetch: FetchManager) -> dict[str, Any]:
    """Machine-readable application manifest built from the live index status."""

    last_error = index_status.get("last_error")
    capabilities: list[dict[str, str]] = []
    if fetch.configured:
        capabilities.append(
            {
                "id": "fetch_documents",
                "label": "Fetch documents",
                "method": "POST",
                "path": "/api/fetch",
                "input": "documents",
            }
        )

    return {
        "name": APP_NAME,
        "version": APP_VERSION,
        "health": {
            "ok": not last_error,
            "detail": "Index is healthy" if not last_error else str(last_error),
        },
        "data": {
            "updated_at": index_status.get("last_scan"),
            "counts": {
                "pdfs": index_status["pdf_count"],
                "specs": index_status["spec_count"],
                "releases": len(index_status["releases"]),
            },
        },
        "capabilities": capabilities,
        "links": {"home": "/", "search": "/api/search"},
    }


def create_app(config: dict[str, Any] | None = None, *, start_watcher: bool | None = None) -> Flask:
    supplied = dict(config or {})
    static_dir = str(
        supplied.get("STATIC_DIR")
        or os.environ.get("SPEC_BUTLER_STATIC")
        or BASE_DIR / "static"
    )

    app = Flask(__name__, static_folder=static_dir, static_url_path="/static")
    app.config.from_mapping(
        STATIC_DIR=static_dir,
        CATALOG_PATH=os.environ.get(
            "SPEC_BUTLER_CATALOG", str(BASE_DIR / "data" / "spec_titles.json")
        ),
        LOG_FILE=os.environ.get("SPEC_BUTLER_LOG", "/tmp/spec_butler.log"),
        SCAN_INTERVAL=float(os.environ.get("SPEC_BUTLER_SCAN_INTERVAL", "5")),
        START_WATCHER=os.environ.get("SPEC_BUTLER_NO_WATCHER") != "1",
        DOWNLOADER=os.environ.get("SPEC_DOWNLOADER", ""),
        RELEASES=os.environ.get("SPEC_BUTLER_RELEASES", ""),
        SYNC_SCRIPT=str(BASE_DIR / "scripts" / "sync_specs.py"),
        METADATA_SCRIPT=str(BASE_DIR / "scripts" / "update_spec_titles.py"),
        FETCH_TIMEOUT=float(os.environ.get("SPEC_BUTLER_FETCH_TIMEOUT", "3600")),
    )
    app.config.update(supplied)

    _configure_logging(str(app.config["LOG_FILE"]))

    index = SpecIndex(
        Path(app.config["STATIC_DIR"]),
        Path(app.config["CATALOG_PATH"]),
        scan_interval=float(app.config["SCAN_INTERVAL"]),
    )
    index.scan()

    if start_watcher is None:
        start_watcher = _as_bool(app.config["START_WATCHER"])
    if start_watcher:
        index.start()
        atexit.register(index.stop)

    app.extensions["spec_index"] = index

    def _after_fetch(documents: list[str]) -> None:
        """Refresh catalog titles for fetched documents, then rescan."""

        script = Path(app.config["METADATA_SCRIPT"])
        if documents and script.is_file():
            try:
                completed = subprocess.run(
                    [
                        sys.executable,
                        str(script),
                        "--documents",
                        ",".join(documents),
                        "--static",
                        str(app.config["STATIC_DIR"]),
                        "--output",
                        str(app.config["CATALOG_PATH"]),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=300,
                )
                if completed.returncode != 0:
                    LOGGER.warning(
                        "Title refresh after fetch failed: %s",
                        (completed.stderr or completed.stdout)[-500:],
                    )
            except (OSError, subprocess.TimeoutExpired) as error:
                LOGGER.warning("Title refresh after fetch failed: %s", error)
        index.scan()

    fetch = FetchManager(
        Path(app.config["STATIC_DIR"]),
        app.config["DOWNLOADER"],
        app.config["RELEASES"],
        Path(app.config["SYNC_SCRIPT"]),
        timeout=float(app.config["FETCH_TIMEOUT"]),
        on_finish=_after_fetch,
    )
    app.extensions["fetch_manager"] = fetch

    @app.get("/")
    def home():
        return render_template("specs.html")

    @app.get("/api/search")
    @app.post("/api/search")
    def api_search():
        return jsonify(_search_request(index))

    @app.get("/api/specs")
    @app.post("/api/specs")
    def api_specs():
        return jsonify(_search_request(index))

    @app.get("/api/status")
    def api_status():
        status = index.status()
        status.update(_status_manifest(status, fetch))
        return jsonify(status)

    @app.post("/api/fetch")
    def api_fetch():
        if not fetch.configured:
            return jsonify({"error": "no downloader configured (set SPEC_DOWNLOADER)"}), 503
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            payload = {}
        raw = payload.get("documents", payload.get("document"))
        if isinstance(raw, str):
            documents = [part.strip() for part in raw.split(",") if part.strip()]
        elif isinstance(raw, list):
            documents = [str(part).strip() for part in raw if str(part).strip()]
        else:
            return jsonify({"error": "documents must be a list or comma-separated string"}), 400
        try:
            result = fetch.start(documents)
        except FetchBusy as error:
            return jsonify({"error": str(error), **fetch.status()}), 409
        except FetchError as error:
            return jsonify({"error": str(error)}), 400
        return jsonify(result), 202

    @app.get("/api/fetch/status")
    def api_fetch_status():
        return jsonify(fetch.status())

    @app.get("/healthz")
    def healthz():
        status = index.status()
        return jsonify(
            {
                "status": "ok" if not status["last_error"] else "degraded",
                "count": status["count"],
                "revision": status["revision"],
            }
        )

    # Compatibility with the original front end/API: a filename -> title map.
    @app.get("/filter")
    @app.post("/filter")
    def legacy_filter():
        payload = {}
        if request.method == "POST":
            parsed = request.get_json(silent=True)
            if isinstance(parsed, dict):
                payload = parsed
        query = str(
            payload.get("search_term", request.args.get("search_input", "")) or ""
        ).strip()
        results = index.search(query)
        return jsonify(
            {
                entry.filename: entry.title or entry.doc_number
                for entry in results
            }
        )

    @app.after_request
    def security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self'; "
            "script-src 'self'; object-src 'none'; base-uri 'none'; "
            "frame-ancestors 'none'",
        )
        return response

    return app


app = create_app()


if __name__ == "__main__":
    app.run(
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "5000")),
        debug=os.environ.get("FLASK_DEBUG") == "1",
    )
