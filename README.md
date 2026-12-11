# 3GPP Spec Butler

A small internal web front end for a local archive of 3GPP specification PDFs.
It scans `static/`, looks up titles from 3GPP metadata, and lets you fuzzy-search
the archive by document number or title.

The application does **not** parse PDF contents.  Document number, release, and
version come from the archive filename; titles come from
`data/spec_titles.json`.

## Features

- No database: the archive is a directory of PDFs plus one JSON metadata file.
- Search by number: `33.328`, `33328`, or `33116-h00`.
- Search by title: for example `SCAS MME` or `IMS media plane`.
- Release filter and "latest only" view.
- "latest" and "duplicate" badges for multiple versions of the same document.
- Hot directory watching: new PDFs are indexed without restarting the service.
- Weekly update timer that can fetch newer versions from the 3GPP FTP archive.
- nginx serves the PDFs directly; gunicorn only runs the application.
- No CDN or external web assets at runtime.

## How it works

1. PDFs are copied into `static/`.
2. `data/spec_titles.json` maps spec numbers such as `33.328` to official 3GPP
   titles.  It is generated from the 3GPP specification series pages.
3. The filename is parsed for the document number, release letter, and version:
   `33328-h10.pdf` -> TS 33.328, Rel-17, version 17.1.0.
4. A background thread rescans `static/` every few seconds and atomically
   replaces the in-memory index when files or the metadata catalog change.
5. The browser talks to a small JSON API and renders the results.

## Quick start

Requirements: Python 3.14 and a folder of 3GPP PDFs.  The checked-in
`shell.nix` provides the full development environment.

### With Nix

```bash
nix-shell

# Put PDFs directly in static/. Subdirectories are not scanned.
cp /path/to/specs/*.pdf static/

# Generate or refresh the title catalog.
python scripts/update_spec_titles.py --static static --output data/spec_titles.json --check

flask run --host 0.0.0.0 --port 5000
```

### With a virtualenv

```bash
python3.14 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt

# Put PDFs directly in static/. Subdirectories are not scanned.
cp /path/to/specs/*.pdf static/

# Generate or refresh the title catalog.
python scripts/update_spec_titles.py --static static --output data/spec_titles.json --check

# Development server (do not bind port 80 as a normal user)
flask --app spec_butler run --host 0.0.0.0 --port 5000
```

Open <http://localhost:5000>.

The Nix shell uses the versions packaged in nixpkgs.  The virtualenv path
installs the exact versions pinned in `requirements.txt`.

## PDF naming

Numeric search and version detection use the usual 3GPP archive names:

```text
<series><document>-<release><version>.pdf
```

Examples:

| File | Document | Release | Version |
| --- | --- | --- | --- |
| `33328-h10.pdf` | TS 33.328 | Rel-17 | 17.1.0 |
| `33128-ha0.pdf` | TS 33.128 | Rel-17 | 17.10.0 |
| `33858-i10.pdf` | TS 33.858 | Rel-18 | 18.1.0 |
| `33129-1-010.pdf` | TS 33.129-1 | unknown | 010 |

Release letters used by 3GPP:

| Letter | Release | Letter | Release |
| --- | --- | --- | --- |
| `a` | Rel-10 | `g` | Rel-16 |
| `b` | Rel-11 | `h` | Rel-17 |
| `c` | Rel-12 | `i` | Rel-18 |
| `d` | Rel-13 | `j` | Rel-19 |
| `e` | Rel-14 | `k` | Rel-20 |
| `f` | Rel-15 | | |

Only top-level `.pdf` files are indexed.  Files whose names do not follow the
convention are still listed and searchable by filename.  Duplicate downloads
such as `33116-h00 (1).pdf` are marked as duplicates, not deleted.

## Metadata catalog

`data/spec_titles.json` is generated from the official 3GPP series pages:

```text
https://www.3gpp.org/dynareport?code=33-series.htm
```

Refresh the series represented by the current archive:

```bash
python scripts/update_spec_titles.py \
    --static static \
    --output data/spec_titles.json \
    --check
```

Refresh a specific series, the complete 21–38 range, or just the series
containing given documents:

```bash
python scripts/update_spec_titles.py --series 24,28,33,36,38
python scripts/update_spec_titles.py --all-series
python scripts/update_spec_titles.py --documents 33.858,38.133
```

The script merges into the existing catalog, so a temporarily unreachable
series does not wipe previous titles.  `--check` reports PDFs in `static/` that
have no catalog entry.  The per-specification pages linked from the series
tables (`https://www.3gpp.org/dynareport/<digits>.htm`, which redirect to the
portal's specification-details page) carry the same title, but at roughly
500 KB per document and with no page at all for multipart numbers such as
`33.129-1`, so the series tables remain the index source.  The checked-in
catalog covers all series 21–38; if a document is still missing from it, the
UI falls back to its document number or filename.

## Keeping the archive up to date

The butler only watches the local folder.  Downloading and converting new
specifications is handled by the separate `3gpp_spec_downloader` project, which
uses the 3GPP FTP archive and is expected to be installed on the server.

`scripts/sync_specs.py`:

1. Reads the document numbers currently present in `static/`.
2. Calls the downloader for those documents with `--latest --pdf --purge`.
3. Adds the newest version in each configured release.
4. Leaves older versions in place.

Example:

```bash
SPEC_DOWNLOADER=/opt/3gpp_spec_downloader/spec_downloader.py \
python scripts/sync_specs.py --releases i,j,k
```

`--releases` is a comma-separated list of release letters.  With `i,j,k`, the
updater keeps the newest Rel-18, Rel-19, and Rel-20 version of each tracked
document.  With no value, it fetches only the single newest version overall.
Older versions in the archive are never deleted; the butler picks up new PDFs
automatically through its directory watcher.

The provided `spec_butler_update.service` and `spec_butler_update.timer` run the
downloader weekly.  Edit the `SPEC_DOWNLOADER` environment variable in the
service if your downloader lives somewhere else.  LibreOffice (`soffice`) must
be installed for DOC/DOCX-to-PDF conversion.

## Fetching documents on demand

When `SPEC_DOWNLOADER` is set, the header shows a **Fetch** field. Enter one or
more document numbers (`33.128, 33.328`) and the butler runs
`scripts/sync_specs.py --documents ...` in the background. New PDFs are indexed
as soon as the fetch finishes; their titles are refreshed from the 3GPP series
index (`update_spec_titles.py --documents ...`) just before the rescan, so
fetched documents show their title immediately instead of their filename.
The same is available over the API:

```bash
curl -X POST http://localhost:5000/api/fetch \
    -H 'Content-Type: application/json' \
    -d '{"documents": "33.128,33.328"}'
curl http://localhost:5000/api/fetch/status
```

Only one fetch runs at a time; a second request returns `409`. The fetch obeys
`SPEC_BUTLER_RELEASES` and reports the downloader output on the status endpoint.

## Production deployment

The checked-in systemd and nginx configuration targets
`/var/www/3GPP_Spec_Butler`.

### 1. Install the application

```bash
sudo mkdir -p /var/www/3GPP_Spec_Butler
sudo rsync -a --exclude .git --exclude .venv ./ /var/www/3GPP_Spec_Butler/
cd /var/www/3GPP_Spec_Butler

sudo python3.14 -m venv .venv
sudo .venv/bin/pip install -r requirements.txt

# Populate the archive.  Keep PDFs top-level inside static/.
sudo cp /path/to/specs/*.pdf static/

sudo .venv/bin/python scripts/update_spec_titles.py \
    --static static \
    --output data/spec_titles.json \
    --check

sudo chown -R www-data:www-data /var/www/3GPP_Spec_Butler
```

### 2. Install systemd units

```bash
sudo cp conf/etc/systemd/system/spec_butler.service /etc/systemd/system/
sudo cp conf/etc/systemd/system/spec_butler_update.service /etc/systemd/system/
sudo cp conf/etc/systemd/system/spec_butler_update.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now spec_butler.service
sudo systemctl enable --now spec_butler_update.timer
```

The application unit runs gunicorn from the virtualenv with one worker and four
threads.  The watcher thread is part of that worker, so multiple workers are not
needed.

Check the timer:

```bash
systemctl list-timers spec_butler_update.timer
journalctl -u spec_butler_update.service -f
```

### 3. Install nginx

```bash
sudo cp conf/etc/nginx/sites-available/spec_butler.conf /etc/nginx/sites-available/
sudo ln -sf /etc/nginx/sites-available/spec_butler.conf \
    /etc/nginx/sites-enabled/spec_butler.conf
sudo nginx -t
sudo systemctl reload nginx
```

The nginx site serves `/static/` directly from
`/var/www/3GPP_Spec_Butler/static/` and proxies everything else to the gunicorn
Unix socket.  The `server_name` is `_`; change it if you use a real hostname.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `SPEC_BUTLER_STATIC` | `./static` | PDF archive directory |
| `SPEC_BUTLER_CATALOG` | `./data/spec_titles.json` | Title catalog |
| `SPEC_BUTLER_LOG` | `/tmp/spec_butler.log` | Rotating log file |
| `SPEC_BUTLER_SCAN_INTERVAL` | `5` | Directory rescan interval in seconds |
| `SPEC_BUTLER_NO_WATCHER` | unset | Set to `1` to disable background scanning |
| `SPEC_DOWNLOADER` | unset | Path used by `scripts/sync_specs.py` |
| `SPEC_BUTLER_RELEASES` | empty (latest overall) | Release letters used by the updater; e.g. `i,j,k` |
| `SPEC_BUTLER_FETCH_TIMEOUT` | `3600` | Seconds before an on-demand fetch is stopped |

The systemd unit sets the archive, catalog, log, and scan interval explicitly.
`SPEC_BUTLER_LOG` is written under `/var/log/spec-butler/`, created by
systemd's `LogsDirectory`.

## HTTP interface

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/` | Search page |
| `GET` | `/api/specs` | Indexed specs; accepts `q`, `release`, `latest` |
| `GET`/`POST` | `/api/search` | Search; JSON keys `query` or `search_term`, `release`, `latest_only` |
| `GET` | `/api/status` | Index status plus machine-readable manifest (health, counts, capabilities, links) |
| `POST` | `/api/fetch` | Download document numbers via the external downloader |
| `GET` | `/api/fetch/status` | Status of the latest fetch |
| `GET` | `/healthz` | Health check |
| `GET`/`POST` | `/filter` | Legacy filename-to-title map |
| `GET` | `/static/<filename>` | PDF, CSS, JS, or favicon (nginx in production) |

Search result fields include `filename`, `doc_number`, `title`, `release`,
`release_label`, `version`, `version_label`, `latest`, `duplicate`, `size`, and
`url`.

### Status manifest

`GET /api/status` keeps the existing index fields (`count`, `revision`,
`last_scan`, `catalog`, `releases`, and so on) and adds a stable manifest for
monitoring and integrations:

```json
{
  "name": "Spec Butler",
  "version": "0.1.0",
  "health": {"ok": true, "detail": "Index is healthy"},
  "data": {
    "updated_at": "2026-01-01T00:00:00+00:00",
    "counts": {"pdfs": 3, "specs": 2, "releases": 2}
  },
  "capabilities": [
    {
      "id": "fetch_documents",
      "label": "Fetch documents",
      "method": "POST",
      "path": "/api/fetch",
      "input": "documents"
    }
  ],
  "links": {"home": "/", "search": "/api/search"}
}
```

`data.updated_at` is the last index scan timestamp and is `null` before the
first scan. `counts.specs` is the number of distinct document numbers.
`capabilities` stays empty unless `SPEC_DOWNLOADER` is configured, and
`health.ok` becomes `false` when the most recent index scan failed.

## Search behaviour

- Numeric queries match the document number first: `33.328` and `33328` both
  find TS 33.328.  Full archive names such as `33116-h00` are matched against
  the filename.
- Text queries match titles, document numbers, and filenames with fuzzy
  matching.
- "Latest only" keeps the newest version of each document.
- The release filter is independent; it can show older releases while keeping
  the latest badge visible.
- Duplicate files are shown but marked; the canonical filename is preferred for
  the latest badge.

## Nix flake

The repository is also a flake:

```bash
nix build .#default
./result/bin/spec-butler --bind 127.0.0.1:8000

nix develop        # Python 3.14 development shell
nix flake check    # package and test check
```

Flake outputs:

| Output | Purpose |
| --- | --- |
| `packages.default` / `packages.spec-butler` | Packaged application and helper commands |
| `apps.default` | Runs `spec-butler` |
| `devShells.default` | Development environment |
| `checks.default` | Builds the package and runs the tests |
| `nixosModules.default` | NixOS service, timer, users, and state directories |

The package installs:

```text
bin/spec-butler
bin/spec-butler-sync
bin/spec-butler-update-metadata
share/3gpp-spec-butler/
```

The packaged `static/` contains the web assets, not the PDF archive.  For a
writable VPS deployment, point the service at state directories:

```text
SPEC_BUTLER_STATIC=/var/lib/spec-butler/static
SPEC_BUTLER_CATALOG=/var/lib/spec-butler/data/spec_titles.json
```

The initial catalog is available inside the package at:

```text
share/3gpp-spec-butler/data/spec_titles.json
```

Copy it into the writable state directory on first start, then let
`spec-butler-update-metadata` refresh it.  `spec-butler` is a gunicorn wrapper;
pass `--bind`, for example:

```bash
spec-butler --bind unix:/run/spec-butler/spec-butler.sock
```

### NixOS module

The flake also exports `nixosModules.default`.  It creates the system user and
group, state directories, systemd service, update service, and timer, and seeds
the static assets plus the initial metadata catalog.

```nix
{
  inputs.spec-butler.url = "github:bnlrnz/3gpp_spec_butler";

  # In your nixosSystem modules:
  modules = [
    spec-butler.nixosModules.default
    ({ pkgs, ... }: {
      services.spec-butler = {
        enable = true;
        dataDir = "/var/lib/spec-butler";

        # Either bind to a local TCP port...
        port = 8080;

        # ...or use a Unix socket instead:
        # bind = "unix:/run/spec-butler/spec-butler.sock";

        updates = {
          enable = true;
          downloader = "/opt/3gpp_spec_downloader/spec_downloader.py";
          releases = [ "i" "j" "k" ];
          extraPackages = [ pkgs.libreoffice ];
        };
      };
    })
  ];
}
```

`port` is a convenience option for `127.0.0.1:<port>`; `bind` takes precedence
when set explicitly.  The default is a Unix socket.

A Caddy reverse proxy can use either form:

```caddyfile
butler.example.com {
    handle /static/* {
        root * /var/lib/spec-butler
        file_server
        header Cache-Control "public, max-age=604800"
    }

    handle {
        reverse_proxy 127.0.0.1:8080
    }
}
```

or, with the default Unix socket:

```caddyfile
butler.example.com {
    reverse_proxy unix//run/spec-butler/spec-butler.sock
}
```

The Nix options translate to the application’s environment variables:

| Nix option | Environment variable |
| --- | --- |
| `staticDir` | `SPEC_BUTLER_STATIC` |
| `catalogFile` | `SPEC_BUTLER_CATALOG` |
| `scanInterval` | `SPEC_BUTLER_SCAN_INTERVAL` |
| `logLevel` | `SPEC_BUTLER_LOG_LEVEL` |
| `watch = false` | `SPEC_BUTLER_NO_WATCHER=1` |
| `updates.downloader` | `SPEC_DOWNLOADER` |
| `updates.releases` | `SPEC_BUTLER_RELEASES` (comma-joined) |
| `extraEnvironment` | Arbitrary additional variables |

`bind`, `port`, `workers`, and `threads` are passed to gunicorn directly, not
through environment variables.  The module does not configure nginx or Caddy
yet; the examples above show the expected proxy shape.  The log file is fixed
at `/var/log/spec-butler/spec_butler.log`; `extraEnvironment` can override
`SPEC_BUTLER_LOG` if needed.

## Development and tests

```bash
nix-shell       # Python 3.14 with all runtime and development dependencies
pytest -q
ruff check .
```

Alternatively install the development dependencies into a virtualenv:

```bash
pip install -r requirements-dev.txt
pytest -q
```

Useful commands:

```bash
python scripts/update_spec_titles.py --check
SPEC_DOWNLOADER=/opt/3gpp_spec_downloader/spec_downloader.py \
    python scripts/sync_specs.py --dry-run
ruff check .
```

The test suite uses temporary PDF files and does not need network access or
LibreOffice.

## Troubleshooting

**New PDFs do not appear immediately.** Check `SPEC_BUTLER_SCAN_INTERVAL` and
`/api/status`.  Files must be directly in `static/` and end in `.pdf`.  The
watcher rescans the directory; it does not follow subdirectories.

**Titles are missing or wrong.** Run
`python scripts/update_spec_titles.py --check`.  The UI falls back to the
document number when a catalog entry is absent.  Refresh the relevant series
with `--series`.

**The update timer fails.** Inspect
`journalctl -u spec_butler_update.service`.  Common causes are an incorrect
`SPEC_DOWNLOADER` path, missing `soffice`, missing network access to
`ftp.3gpp.org`, or `www-data` not being able to write to `static/` or `data/`.

**502 Bad Gateway.** Check `systemctl status spec_butler` and
`journalctl -u spec_butler`.  Verify that the gunicorn socket path in the nginx
config matches `/var/www/3GPP_Spec_Butler/spec_butler.sock` and that nginx can
reach it.

**Search is slow.** The index is only filenames and metadata; it should stay
fast even for thousands of PDFs.  If it is not, check `/api/status` for repeated
scans and inspect the service log.

## Security

This is an internal tool with no authentication.  Do not expose it to the public
internet.  The application sets basic security headers and does not use external
CDNs, but access control belongs at the network or reverse-proxy layer.

## Status and roadmap

Current behaviour is intentionally simple: one directory, one JSON catalog, one
in-memory index.  Possible future work:

- Full-text search inside PDFs with SQLite FTS5 and page anchors.
- Direct links from specifications to related SCAS test cases.
- Optional per-user saved searches and favourites.
- A container image for simpler deployment.

## License

Internal project.  Add a license before distributing it outside the organization.
