{ pkgs ? import <nixpkgs> {} }:
pkgs.mkShell {
  buildInputs = [
    pkgs.python314
    pkgs.python314Packages.flask
    pkgs.python314Packages.gunicorn
    pkgs.python314Packages.thefuzz
    pkgs.python314Packages.rapidfuzz
    pkgs.python314Packages.certifi
    pkgs.python314Packages.pytest
    pkgs.python314Packages.ruff
  ];

  shellHook = ''
    export SPEC_BUTLER_STATIC="$PWD/static"
    export SPEC_BUTLER_CATALOG="$PWD/data/spec_titles.json"
    export FLASK_APP=spec_butler

    echo "3GPP Spec Butler development shell"
    echo "  Python: $(python --version 2>&1)"
    echo "  Run:    flask run --host 0.0.0.0 --port 5000"
    echo "  Test:   pytest"
    echo "  Lint:   ruff check ."
  '';
}
