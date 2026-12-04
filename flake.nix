{
  description = "3GPP Spec Butler - local search front end for 3GPP specification PDFs";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
  };

  outputs = { self, nixpkgs }:
    let
      version = "0.2.0";
      systems = [
        "x86_64-linux"
        "aarch64-linux"
      ];
      forAllSystems = f:
        nixpkgs.lib.genAttrs systems
          (system: f system nixpkgs.legacyPackages.${system});
    in {
      packages = forAllSystems (system: pkgs:
        let
          runtimePython = pkgs.python314.withPackages (ps: with ps; [
            flask
            gunicorn
            thefuzz
            rapidfuzz
            certifi
          ]);

          spec-butler = pkgs.stdenv.mkDerivation {
            pname = "3gpp-spec-butler";
            inherit version;

            src = self;

            nativeBuildInputs = [ pkgs.makeWrapper ];
            dontConfigure = true;
            dontBuild = true;

            installPhase = ''
              runHook preInstall

              mkdir -p $out/share/3gpp-spec-butler
              cp -r \
                spec_butler.py \
                spec_metadata.py \
                wsgi.py \
                templates \
                static \
                data \
                scripts \
                $out/share/3gpp-spec-butler/

              makeWrapper ${runtimePython}/bin/gunicorn $out/bin/spec-butler \
                --add-flags "--chdir $out/share/3gpp-spec-butler --pythonpath $out/share/3gpp-spec-butler wsgi:app"

              makeWrapper ${runtimePython}/bin/python $out/bin/spec-butler-sync \
                --add-flags "$out/share/3gpp-spec-butler/scripts/sync_specs.py"

              makeWrapper ${runtimePython}/bin/python $out/bin/spec-butler-update-metadata \
                --add-flags "$out/share/3gpp-spec-butler/scripts/update_spec_titles.py"

              runHook postInstall
            '';

            meta = with pkgs.lib; {
              description = "Search front end for a local 3GPP specification PDF archive";
              homepage = "https://github.com/bnlrnz/3gpp_spec_butler";
              mainProgram = "spec-butler";
              platforms = systems;
            };
          };
        in {
          default = spec-butler;
          inherit spec-butler;
        });

      apps = forAllSystems (system: pkgs: {
        default = {
          type = "app";
          program = "${self.packages.${system}.default}/bin/spec-butler";
          meta.description = "Run the 3GPP Spec Butler web application";
        };
      });

      devShells = forAllSystems (system: pkgs:
        let
          python = pkgs.python314.withPackages (ps: with ps; [
            flask
            gunicorn
            thefuzz
            rapidfuzz
            certifi
            pytest
            ruff
          ]);
        in {
          default = pkgs.mkShell {
            packages = [ python ];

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
          };
        });

      checks = forAllSystems (system: pkgs:
        let
          python = pkgs.python314.withPackages (ps: with ps; [
            flask
            gunicorn
            thefuzz
            rapidfuzz
            certifi
            pytest
          ]);
        in {
          default = pkgs.runCommand "3gpp-spec-butler-tests" {
            nativeBuildInputs = [ python ];
          } ''
            cp -r ${self}/. .
            chmod -R u+w .
            pytest
            mkdir -p $out
          '';
        });

      nixosModules.default = import ./nix/module.nix { inherit self; };
    };
}
