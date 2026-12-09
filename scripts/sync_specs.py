#!/usr/bin/env python3
"""Fetch newer 3GPP versions for the documents already in the archive.

This is intentionally a small wrapper around the separate
``3gpp_spec_downloader`` project.  It:

1. Reads the document numbers currently present in ``--static``.
2. Downloads the newest version of each document in the configured releases.
3. Converts the downloads to PDF and removes the ZIP/DOC intermediates.
4. Leaves the butler running; its directory watcher indexes the new PDFs.

The downloader defaults to ``$SPEC_DOWNLOADER``.  Set ``SPEC_BUTLER_RELEASES``
to a comma-separated list of 3GPP release letters, or pass ``--releases``.
"""

from __future__ import annotations

import argparse
import fcntl
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_DIR = SCRIPT_DIR.parent
sys.path.insert(0, str(REPO_DIR))

from spec_metadata import parse_spec_filename  # noqa: E402

DEFAULT_RELEASES = os.environ.get("SPEC_BUTLER_RELEASES", "")
DOCUMENT_RE = re.compile(r"^\d{2}\.\d{3}(-\d+)?$")


def document_numbers(static_dir: Path) -> list[str]:
    numbers: set[str] = set()
    for path in sorted(static_dir.glob("*.pdf")):
        name = parse_spec_filename(path.name)
        if name.doc_key:
            numbers.add(name.doc_key)
    return sorted(numbers)


def requested_documents(value: str) -> list[str]:
    numbers = [part.strip() for part in value.split(",") if part.strip()]
    invalid = [number for number in numbers if not DOCUMENT_RE.match(number)]
    if invalid:
        raise ValueError(f"invalid document number(s): {', '.join(invalid)}")
    return sorted(set(numbers))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--downloader",
        type=Path,
        default=Path(os.environ["SPEC_DOWNLOADER"]) if os.environ.get("SPEC_DOWNLOADER") else None,
        help="path to spec_downloader.py (default: $SPEC_DOWNLOADER)",
    )
    parser.add_argument(
        "--static",
        type=Path,
        default=Path(os.environ.get("SPEC_BUTLER_STATIC", REPO_DIR / "static")),
        help="PDF archive directory (default: $SPEC_BUTLER_STATIC or ./static)",
    )
    parser.add_argument(
        "--releases",
        default=DEFAULT_RELEASES,
        help="comma-separated release letters (default: $SPEC_BUTLER_RELEASES or latest only)",
    )
    parser.add_argument(
        "--documents",
        help="comma-separated document numbers to fetch instead of scanning the archive",
    )
    parser.add_argument("--force", action="store_true", help="re-download even if output exists")
    parser.add_argument("--dry-run", action="store_true", help="print the command without running it")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.downloader is None:
        print("error: pass --downloader or set SPEC_DOWNLOADER", file=sys.stderr)
        return 2
    if not args.downloader.is_file():
        print(f"error: downloader not found: {args.downloader}", file=sys.stderr)
        return 2
    if not args.static.is_dir():
        print(f"error: archive directory not found: {args.static}", file=sys.stderr)
        return 2

    numbers = document_numbers(args.static)
    if args.documents:
        try:
            numbers = requested_documents(args.documents)
        except ValueError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
    if not numbers:
        print(f"No PDF document numbers found in {args.static}", file=sys.stderr)
        return 0

    lock_path = args.static.parent / "data" / ".sync.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "w", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Another sync is already running; exiting.", file=sys.stderr)
            return 0

        if shutil.which("soffice") is None:
            print(
                "warning: LibreOffice (soffice) is not in PATH; the downloader "
                "will not be able to convert DOC/DOCX files to PDF",
                file=sys.stderr,
            )

        with tempfile.NamedTemporaryFile(
            "w", suffix=".txt", prefix="spec-butler-docs-", delete=False
        ) as document_list:
            document_list.write("\n".join(numbers) + "\n")
            list_path = Path(document_list.name)

        command = [
            sys.executable,
            str(args.downloader),
            "-l",
            str(list_path),
            "--latest",
            "--pdf",
            "--purge",
            "-o",
            str(args.static),
        ]
        if args.releases.strip():
            command[4:4] = ["-v", args.releases]
        if args.force:
            command.append("--force")

        print(f"Tracking {len(numbers)} documents ({args.releases.strip() or 'latest only'})")
        print(" ".join(command))
        if args.dry_run:
            list_path.unlink(missing_ok=True)
            return 0

        try:
            completed = subprocess.run(command, check=False)
        finally:
            list_path.unlink(missing_ok=True)

        return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
