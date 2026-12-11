{ self }:
{ config, lib, pkgs, ... }:

let
  cfg = config.services.spec-butler;
  pkg = cfg.package;
  packageShare = "${pkg}/share/3gpp-spec-butler";

  environment = [
    "SPEC_BUTLER_STATIC=${toString cfg.staticDir}"
    "SPEC_BUTLER_CATALOG=${toString cfg.catalogFile}"
    "SPEC_BUTLER_LOG=/var/log/spec-butler/spec_butler.log"
    "SPEC_BUTLER_SCAN_INTERVAL=${toString cfg.scanInterval}"
    "SPEC_BUTLER_LOG_LEVEL=${cfg.logLevel}"
  ]
  ++ lib.optional (!cfg.watch) "SPEC_BUTLER_NO_WATCHER=1"
  ++ lib.optional (cfg.updates.downloader != null)
    "SPEC_DOWNLOADER=${cfg.updates.downloader}"
  ++ lib.optional (cfg.updates.releases != [ ])
    "SPEC_BUTLER_RELEASES=${lib.concatStringsSep "," cfg.updates.releases}"
  ++ lib.mapAttrsToList (name: value: "${name}=${value}") cfg.extraEnvironment;

  writablePaths = [
    cfg.dataDir
    cfg.staticDir
    (builtins.dirOf cfg.catalogFile)
  ];
in {
  options.services.spec-butler = {
    enable = lib.mkEnableOption "the 3GPP Spec Butler web application";

    package = lib.mkOption {
      type = lib.types.package;
      default = self.packages.${pkgs.stdenv.hostPlatform.system}.default;
      defaultText = lib.literalExpression "spec-butler.packages.\${pkgs.stdenv.hostPlatform.system}.default";
      description = "The Spec Butler package to run.";
    };

    user = lib.mkOption {
      type = lib.types.str;
      default = "spec-butler";
      description = "User account that runs the application.";
    };

    group = lib.mkOption {
      type = lib.types.str;
      default = "spec-butler";
      description = "Group that owns the application state.";
    };

    port = lib.mkOption {
      type = lib.types.nullOr lib.types.port;
      default = null;
      description = ''
        Convenience TCP port bound to 127.0.0.1.  This is translated to
        gunicorn's --bind argument.  Ignored when bind is set explicitly.
      '';
    };

    createUser = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Create the configured system user.";
    };

    createGroup = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Create the configured system group.";
    };

    dataDir = lib.mkOption {
      type = lib.types.path;
      default = "/var/lib/spec-butler";
      description = "Writable state directory for PDFs, metadata, and working files.";
    };

    staticDir = lib.mkOption {
      type = lib.types.path;
      default = "${config.services.spec-butler.dataDir}/static";
      description = "Directory served as /static/ and used as the PDF archive.";
    };

    catalogFile = lib.mkOption {
      type = lib.types.path;
      default = "${config.services.spec-butler.dataDir}/data/spec_titles.json";
      description = "Writable metadata catalog path.";
    };

    logLevel = lib.mkOption {
      type = lib.types.enum [ "DEBUG" "INFO" "WARNING" "ERROR" "CRITICAL" ];
      default = "INFO";
      description = "Python logging level.";
    };

    bind = lib.mkOption {
      type = lib.types.str;
      default =
        if config.services.spec-butler.port != null
        then "127.0.0.1:${toString config.services.spec-butler.port}"
        else "unix:/run/spec-butler/spec-butler.sock";
      description = ''
        Gunicorn bind address, for example a Unix socket or 127.0.0.1:8000.
        Defaults to 127.0.0.1:<port> when port is set, otherwise to the
        default Unix socket.
      '';
    };

    workers = lib.mkOption {
      type = lib.types.ints.positive;
      default = 1;
      description = "Number of gunicorn workers.";
    };

    threads = lib.mkOption {
      type = lib.types.ints.positive;
      default = 4;
      description = "Number of gunicorn threads per worker.";
    };

    scanInterval = lib.mkOption {
      type = lib.types.ints.positive;
      default = 5;
      description = "Seconds between PDF directory scans.";
    };

    watch = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = "Enable background hot reloading of the PDF directory.";
    };

    extraEnvironment = lib.mkOption {
      type = lib.types.attrsOf lib.types.str;
      default = { };
      description = "Additional environment variables for the application service.";
    };

    extraPackages = lib.mkOption {
      type = lib.types.listOf lib.types.package;
      default = [ ];
      description = ''
        Extra packages on the application service PATH. Set this when the
        downloader is configured so on-demand fetches can run LibreOffice.
      '';
    };

    updates = {
      enable = lib.mkEnableOption "periodic 3GPP document and metadata updates";

      downloader = lib.mkOption {
        type = lib.types.nullOr lib.types.str;
        default = null;
        description = "Path to the external spec_downloader.py script.";
      };

      releases = lib.mkOption {
        type = lib.types.listOf lib.types.str;
        default = [ ];
        description = "3GPP release letters to keep up to date; empty means latest overall.";
      };

      interval = lib.mkOption {
        type = lib.types.str;
        default = "weekly";
        description = "systemd OnCalendar expression for update runs.";
      };

      randomizedDelaySec = lib.mkOption {
        type = lib.types.str;
        default = "1h";
        description = "Random delay added to update runs.";
      };

      extraPackages = lib.mkOption {
        type = lib.types.listOf lib.types.package;
        default = [ ];
        description = "Extra packages for the update service, such as LibreOffice.";
      };
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = !cfg.updates.enable || cfg.updates.downloader != null;
        message = "services.spec-butler.updates.downloader must be set when updates are enabled.";
      }
    ];

    users.users.${cfg.user} = lib.mkIf cfg.createUser {
      isSystemUser = true;
      group = cfg.group;
      home = cfg.dataDir;
    };

    users.groups.${cfg.group} = lib.mkIf cfg.createGroup { };

    systemd.tmpfiles.rules = [
      "d ${toString cfg.dataDir} 0755 ${cfg.user} ${cfg.group} -"
      "d ${toString cfg.staticDir} 0755 ${cfg.user} ${cfg.group} -"
      "d ${toString (builtins.dirOf cfg.catalogFile)} 0750 ${cfg.user} ${cfg.group} -"
    ];

    systemd.services.spec-butler = {
      description = "3GPP Spec Butler";
      wantedBy = [ "multi-user.target" ];
      after = [ "network.target" ];
      path = cfg.extraPackages;
      preStart = ''
        set -eu
        ${pkgs.coreutils}/bin/install -m 0644 ${packageShare}/static/app.js ${cfg.staticDir}/app.js
        ${pkgs.coreutils}/bin/install -m 0644 ${packageShare}/static/style.css ${cfg.staticDir}/style.css
        ${pkgs.coreutils}/bin/install -m 0644 ${packageShare}/static/favicon.svg ${cfg.staticDir}/favicon.svg
        ${pkgs.coreutils}/bin/install -m 0644 ${packageShare}/static/favicon.ico ${cfg.staticDir}/favicon.ico
        if [ ! -e ${cfg.catalogFile} ]; then
          ${pkgs.coreutils}/bin/install -m 0640 ${packageShare}/data/spec_titles.json ${cfg.catalogFile}
        fi
      '';
      serviceConfig = {
        User = cfg.user;
        Group = cfg.group;
        WorkingDirectory = cfg.dataDir;
        RuntimeDirectory = "spec-butler";
        RuntimeDirectoryMode = "0750";
        LogsDirectory = "spec-butler";
        Environment = environment;
        ExecStart = "${pkg}/bin/spec-butler --bind ${cfg.bind} --workers ${toString cfg.workers} --threads ${toString cfg.threads}";
        Restart = "always";
        RestartSec = 3;
        UMask = "0027";
        NoNewPrivileges = true;
        PrivateTmp = true;
        ProtectHome = true;
        ProtectSystem = "full";
        ReadWritePaths = writablePaths;
      };
    };

    systemd.services.spec-butler-update = lib.mkIf cfg.updates.enable {
      description = "Update 3GPP specifications for Spec Butler";
      after = [ "network-online.target" ];
      wants = [ "network-online.target" ];
      path = [ pkgs.coreutils ] ++ cfg.updates.extraPackages;
      serviceConfig = {
        Type = "oneshot";
        User = cfg.user;
        Group = cfg.group;
        WorkingDirectory = cfg.dataDir;
        Environment = environment ++ [
          "SPEC_DOWNLOADER=${cfg.updates.downloader}"
          "SPEC_BUTLER_RELEASES=${lib.concatStringsSep "," cfg.updates.releases}"
          "HOME=${cfg.dataDir}"
        ];
        TimeoutStartSec = "2h";
        Nice = 10;
        IOSchedulingClass = "idle";
        UMask = "0022";
        NoNewPrivileges = true;
        PrivateTmp = true;
        ProtectHome = true;
        ProtectSystem = "full";
        ReadWritePaths = writablePaths;
      };
      script = ''
        ${pkg}/bin/spec-butler-sync || true
        ${pkg}/bin/spec-butler-update-metadata
      '';
    };

    systemd.timers.spec-butler-update = lib.mkIf cfg.updates.enable {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = cfg.updates.interval;
        Persistent = true;
        RandomizedDelaySec = cfg.updates.randomizedDelaySec;
      };
    };
  };
}
