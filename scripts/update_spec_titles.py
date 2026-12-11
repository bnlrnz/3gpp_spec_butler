#!/usr/bin/env python3
"""Generate data/spec_titles.json from the official 3GPP series pages.

The 3GPP site exposes one HTML table per series, for example:

    https://www.3gpp.org/dynareport?code=33-series.htm

The tables contain the specification number and title.  This script scrapes
those tables once, merges the result into an existing catalog, and writes a
small JSON file that the butler can load offline.

Examples:

    python scripts/update_spec_titles.py
    python scripts/update_spec_titles.py --series 24,28,33,36,38
    python scripts/update_spec_titles.py --all-series
    python scripts/update_spec_titles.py --documents 33.858,38.133

Titles are taken from the per-series index pages, which list every
specification in the series (number, type, title) in one table.  The
per-specification pages linked from there
(``https://www.3gpp.org/dynareport/<digits>.htm``) only repeat the same
title on a much larger page and do not exist for multipart numbers such
as ``33.129-1``, so they are not used.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_DIR = SCRIPT_DIR.parent
sys.path.insert(0, str(REPO_DIR))

from spec_metadata import parse_spec_filename  # noqa: E402

BASE_URL = "https://www.3gpp.org/dynareport?code={series}-series.htm"
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
DOCUMENT_RE = re.compile(r"^\d{2}\.[0-9A-Za-z]+(-[0-9A-Za-z]+)*$")
ROW_RE = re.compile(
    r"<tr[^>]*>.*?"
    r"<td[^>]*>\s*(?P<type>TS|TR)\s*<a[^>]*>\s*(?P<number>[^<]+?)\s*</a>.*?</td>\s*"
    r"<td[^>]*>(?P<title>.*?)</td>",
    re.IGNORECASE | re.DOTALL,
)


def _clean(value: str) -> str:
    value = re.sub(r"<[^>]+>", " ", value or "")
    value = html.unescape(value)
    return re.sub(r"\s+", " ", value).strip()


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def fetch_series(series: str, timeout: float, user_agent: str) -> str:
    url = BASE_URL.format(series=series)
    request = urllib.request.Request(url, headers={"User-Agent": user_agent})
    with urllib.request.urlopen(request, timeout=timeout, context=_ssl_context()) as response:
        return response.read().decode("utf-8", errors="replace")


def parse_titles(page: str) -> dict[str, dict]:
    specs: dict[str, dict] = {}
    for match in ROW_RE.finditer(page):
        doc_type = match.group("type").upper()
        number = _clean(match.group("number"))
        title = _clean(match.group("title"))
        if not number or not title:
            continue
        specs[number] = {
            "type": doc_type,
            "number": number,
            "title": title,
            "series": number.split(".", 1)[0] if "." in number else "",
        }
    return specs


def parse_documents(value: str) -> list[str]:
    """Validate a comma-separated document list; letter suffixes uppercased."""

    numbers = [part.strip().upper() for part in value.split(",") if part.strip()]
    invalid = [number for number in numbers if not DOCUMENT_RE.match(number)]
    if invalid:
        raise ValueError(f"invalid document number(s): {', '.join(invalid)}")
    return sorted(set(numbers))


def detect_series(static_dir: Path) -> list[str]:
    series: set[str] = set()
    for path in sorted(static_dir.glob("*.pdf")):
        name = parse_spec_filename(path.name)
        if name.series:
            series.add(name.series)
    return sorted(series)


def load_existing(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"specs": {}}
    except (OSError, json.JSONDecodeError) as exc:
        print(f"warning: cannot read existing catalog {path}: {exc}", file=sys.stderr)
        return {"specs": {}}
    if not isinstance(data, dict) or not isinstance(data.get("specs"), dict):
        return {"specs": {}}
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--static",
        type=Path,
        default=Path(os.environ.get("SPEC_BUTLER_STATIC", REPO_DIR / "static")),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(
            os.environ.get("SPEC_BUTLER_CATALOG", REPO_DIR / "data" / "spec_titles.json")
        ),
    )
    parser.add_argument(
        "--series",
        help="comma-separated 3GPP series, e.g. 24,28,33,36,38; default: detect from --static",
    )
    parser.add_argument(
        "--all-series",
        action="store_true",
        help="refresh series 21 through 38",
    )
    parser.add_argument(
        "--documents",
        help="comma-separated document numbers, e.g. 33.858,38.133; "
        "refreshes the series containing them and reports requested "
        "documents that stay missing from the catalog",
    )
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--user-agent", default=DEFAULT_USER_AGENT)
    parser.add_argument(
        "--check",
        action="store_true",
        help="report documents in --static that have no title in the catalog",
    )
    args = parser.parse_args(argv)

    documents: list[str] = []
    if args.documents:
        try:
            documents = parse_documents(args.documents)
        except ValueError as error:
            parser.error(str(error))

    if args.all_series:
        series_list = [str(number) for number in range(21, 39)]
    elif args.series or documents:
        chosen = {token.strip() for token in (args.series or "").split(",") if token.strip()}
        chosen.update(number.split(".", 1)[0] for number in documents)
        series_list = sorted(chosen)
    else:
        series_list = detect_series(args.static)
        if not series_list:
            parser.error("no PDFs found in --static and no --series/--all-series/--documents given")

    existing = load_existing(args.output)
    specs: dict[str, dict] = dict(existing.get("specs", {}))
    fetched_series: list[str] = []
    failures = 0

    for series in series_list:
        try:
            page = fetch_series(series, args.timeout, args.user_agent)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            print(f"warning: could not fetch series {series}: {exc}", file=sys.stderr)
            failures += 1
            continue

        parsed = parse_titles(page)
        if not parsed:
            print(f"warning: no titles found for series {series}", file=sys.stderr)
            failures += 1
            continue

        specs.update(parsed)
        fetched_series.append(series)
        print(f"series {series}: {len(parsed)} titles")

    if not fetched_series and not specs:
        print("no metadata could be fetched", file=sys.stderr)
        return 1

    output = {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source": BASE_URL,
        "series": sorted(set(existing.get("series", [])) | set(fetched_series)),
        "specs": dict(sorted(specs.items())),
    }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_name(f"{args.output.name}.tmp")
    temporary.write_text(
        json.dumps(output, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    temporary.replace(args.output)
    print(f"wrote {len(specs)} titles to {args.output}")

    missing_requested = [number for number in documents if number not in specs]
    if missing_requested:
        print("requested documents without a catalog title:", file=sys.stderr)
        for item in missing_requested:
            print(f"  {item}", file=sys.stderr)

    if args.check:
        missing = []
        for path in sorted(args.static.glob("*.pdf")):
            name = parse_spec_filename(path.name)
            if name.doc_key and name.doc_key not in specs:
                missing.append(f"{path.name} ({name.doc_key})")
        if missing:
            print("documents without a catalog title:", file=sys.stderr)
            for item in missing:
                print(f"  {item}", file=sys.stderr)
            return 1
        print("all PDFs in --static have a catalog title")

    if missing_requested:
        return 1
    return 1 if failures and not fetched_series else 0


if __name__ == "__main__":
    raise SystemExit(main())
