# Native upstream working set: six module services, the gateway and Mongo,
# run as bare processes under process-compose.
#
# This is the phase 0 "runnable for local use" stack, not the golden reference.
# Environments are resolved by micromamba and pip at first run and kept in a
# state directory, so they are not reproducible derivations. Phase 2 replaces
# them with pinned x86_64-linux derivations for golden outputs.
{ pkgs, lib, inputs }:
let
  weights = import ../weights { inherit pkgs inputs; };
  specs = import ./modules.nix { inherit pkgs lib inputs weights; };

  stateDir = ''''${ASKCOS_AMNESIC_STATE:-''${XDG_STATE_HOME:-$HOME/.local/state}/askcos2_amnesic}'';

  specHash = spec: builtins.substring 0 12 (builtins.hashString "sha256" (builtins.toJSON {
    inherit (spec) conda pip;
    system = pkgs.stdenv.hostPlatform.system;
  }));

  # Create the module's environment if its spec changed, copy the pinned
  # source somewhere writable (upstream writes ./logs), and leave the shell in
  # it with the environment on PATH. Shared by the service launcher and by
  # upstream-python, which runs a script against the same interpreter and the
  # same pinned source — the only way to ask upstream's own RDKit a question.
  prelude = name: spec: ''
      state="${stateDir}"
      export MAMBA_ROOT_PREFIX="$state/mamba"
      env="$state/envs/${name}-${specHash spec}"
      work="$state/work/${name}"
      mkdir -p "$state/envs" "$state/work"

      if [ ! -e "$env/.ready" ]; then
        echo "upstream-${name}: creating environment at $env"
        rm -rf "$env"
        ${lib.concatMapStringsSep "\n" (step: ''
          micromamba ${if step == builtins.head spec.conda then "create" else "install"} -y -p "$env" \
            ${lib.concatMapStringsSep " " (c: "-c ${c}") step.channels} \
            ${lib.escapeShellArgs step.packages}
        '') spec.conda}
        ${lib.concatMapStringsSep "\n" (step: ''
          "$env/bin/python" -m pip install --no-input --disable-pip-version-check \
            ${lib.escapeShellArgs step}
        '') spec.pip}
        touch "$env/.ready"
      fi

      ${lib.optionalString runsConda ''
      # torch ships libraries that ask the loader for an executable stack.
      # glibc used to allow it; current glibc refuses outright, and the
      # only sign is a torchserve worker that dies on import while the
      # port stays open ("libtorch_cpu.so: cannot enable executable stack
      # as shared object requires"). Clearing the flag is the usual
      # remedy, and nothing upstream wants an executable stack.
      while IFS= read -r so; do
        if readelf -lW "$so" 2>/dev/null | grep -q 'GNU_STACK.*RWE'; then
          echo "upstream-${name}: clearing executable stack on $so"
          patchelf --clear-execstack "$so" \
            || echo "upstream-${name}: could not clear it; needs patchelf >= 0.18"
        fi
      done < <(find "$env" -name 'lib*.so*' -path '*torch*' 2>/dev/null)
      ''}

      if [ "$(cat "$work/.src" 2>/dev/null || true)" != "${spec.src}" ]; then
        rm -rf "$work"
        mkdir -p "$work"
        cp -R ${spec.src}/. "$work/"
        chmod -R u+w "$work"
        echo "${spec.src}" > "$work/.src"
      fi

      cd "$work"
      export PATH="$env/bin:$PATH"
      export CUDA_VISIBLE_DEVICES=10
      ${spec.preStart or ""}
      ${lib.concatStringsSep "\n" (lib.mapAttrsToList (k: v: "export ${k}=${lib.escapeShellArg v}") (spec.env or { }))}
  '';

  # Upstream's environments are conda's: generic, dynamically linked binaries
  # that expect an FHS filesystem. A NixOS host has none — its
  # /lib64/ld-linux-x86-64.so.2 is a stub that only prints why it can't run
  # them — so on Linux everything that executes one runs inside an FHS root.
  # That is both the pip steps, which run the environment's own python, and
  # the service itself. Elsewhere (a Mac, an ordinary distribution) the
  # command runs directly, as it always has.
  #
  # The environments bring their own libraries; this supplies the loader and
  # the few system ones conda packages expect to find already there.
  fhsTargets = p: with p; [
      micromamba
      coreutils
      bashInteractive
      findutils
      gnugrep
      gnused
      gnutar
      gzip
      which
      zlib
      bzip2
      xz
      zstd
      openssl
      libffi
      ncurses
      readline
      sqlite
      expat
      glib
      util-linux
      libxml2
      libxcrypt-legacy
      stdenv.cc.cc.lib # libstdc++ and libgomp: torch and rdkit want both
    ];

  runsConda = pkgs.stdenv.hostPlatform.isLinux;

  # What the post-install fixup in `prelude` needs, and only on Linux.
  # patchelf 0.15, which is `pkgs.patchelf` here, has no --clear-execstack:
  # it reads the flag as a filename and reports "getting info about
  # '--clear-execstack'", which looks like a missing file rather than a
  # missing feature. The option arrived in 0.18.
  fixupTools = lib.optionals runsConda [
    pkgs.patchelfUnstable
    pkgs.binutils
    pkgs.findutils
    pkgs.gnugrep
  ];

  # The script becomes the FHS root's own `runScript`, rather than being
  # spliced into `askcos-fhs -c '...'`. Quoting it to survive one more shell
  # leaves the pip package lists as `'\''rdkit==…'\''`, and shellcheck fails
  # the build over the `$`s inside the resulting single quotes (SC2016) — so
  # the wrapper passes a path, and arguments reach it untouched.
  inFhs = binName: inner:
    let
      root = pkgs.buildFHSEnv {
        name = "fhs-${binName}";
        targetPkgs = fhsTargets;
        runScript = "${inner}/bin/${binName}";
        # The root brings its own /etc, which hides the host's. One thing
        # under there has to come through: the CA that the fermenter's
        # outbound proxy signs with, which every `*_CA_BUNDLE` and
        # `SSL_CERT_FILE` in the environment names. Without it conda resolves
        # (it reads the bundle from its own package) and pip does not:
        # "Could not find a suitable TLS CA certificate bundle". `-try`, so a
        # machine with no proxy is not a build failure.
        extraBwrapArgs = [ "--ro-bind-try /etc/ferment /etc/ferment" ];
      };
    in
    pkgs.writeShellApplication {
      name = binName;
      text = ''exec ${root}/bin/fhs-${binName} "$@"'';
    };

  # On a Mac or an ordinary distribution the script is the package; on a NixOS
  # guest the FHS wrapper is, and the script is what it runs.
  maybeInFhs = binName: inner: if runsConda then inFhs binName inner else inner;

  launcher = name: spec: maybeInFhs "upstream-${name}" (pkgs.writeShellApplication {
    name = "upstream-${name}";
    runtimeInputs = [ pkgs.micromamba pkgs.coreutils ] ++ fixupTools ++ (spec.runtimeInputs or [ ]);
    text = ''
      ${prelude name spec}
      ${spec.preLaunch or ""}
    '' + (
      if spec ? stopCmd
      then
        # Some services leave something behind when their launcher is killed:
        # torchserve's JVM outlives the wrapper that started it, even with
        # --foreground, so `stack down` returns with the port still held and
        # the next launch refuses. Such a service keeps a shell above it to
        # run its own stop command on the way out, rather than being exec'd
        # over. Teardown is half of what this stack is for.
        ''
          trap '${spec.stopCmd} >/dev/null 2>&1 || true' EXIT INT TERM
          ${spec.start} &
          wait $!
        ''
      else ''
        exec ${spec.start}
      ''
    );
  });

  # Run a Python script inside a module's own environment, with the module's
  # pinned source importable. Used to record what upstream's RDKit does.
  pythonIn = name: spec: maybeInFhs "upstream-python-${name}" (pkgs.writeShellApplication {
    name = "upstream-python-${name}";
    runtimeInputs = [ pkgs.micromamba pkgs.coreutils ] ++ fixupTools;
    text = ''
      ${prelude name spec}
      exec python "$@"
    '';
  });

  launchers = lib.mapAttrs launcher specs;
  pythons = lib.mapAttrs pythonIn specs;

  mongo = pkgs.writeShellApplication {
    name = "upstream-mongo";
    runtimeInputs = [ pkgs.mongodb-ce pkgs.coreutils ];
    text = ''
      state="${stateDir}"
      mkdir -p "$state/mongo"
      exec mongod --dbpath "$state/mongo" --bind_ip 127.0.0.1 --port 27017 \
        --wiredTigerCacheSizeGB 1.5 --quiet
    '';
  };

  portProbe = port: {
    exec.command = "${pkgs.netcat}/bin/nc -z 127.0.0.1 ${toString port}";
    initial_delay_seconds = 2;
    period_seconds = 5;
    timeout_seconds = 3;
    # First run builds conda environments, which takes many minutes.
    failure_threshold = 720;
  };

  processCompose = pkgs.writeText "process-compose.yaml" (builtins.toJSON {
    version = "0.5";
    processes =
      {
        mongo = {
          command = "${mongo}/bin/upstream-mongo";
          readiness_probe = portProbe 27017;
          shutdown.signal = 15;
          # A port still held by a previous run resolves itself on a retry.
          availability = { restart = "on_failure"; max_restarts = 5; backoff_seconds = 5; };
        };
      }
      // lib.mapAttrs
        (name: spec: {
          command = "${launchers.${name}}/bin/upstream-${name}";
          readiness_probe =
            if spec ? readyExec
            then portProbe spec.port // { exec.command = spec.readyExec; }
            else portProbe spec.port;
          availability.restart = "on_failure";
          availability.max_restarts = 3;
        } // lib.optionalAttrs (spec ? dependsOn) {
          depends_on = lib.genAttrs spec.dependsOn (_: { condition = "process_healthy"; });
        })
        specs;
  });

  stack = pkgs.writeShellApplication {
    name = "upstream-stack";
    runtimeInputs = [ pkgs.process-compose ];
    text = ''
      port="''${PC_PORT:-8089}"
      # Only `up` takes a configuration file; the client subcommands reject it.
      if [ $# -eq 0 ] || [ "$1" = "up" ]; then
        exec process-compose -f ${processCompose} -p "$port" "$@"
      fi
      exec process-compose -p "$port" "$@"
    '';
  };

  # The process list as data: what runs, on which port, after what. Anything
  # that stands this stack up somewhere other than process-compose reads this
  # rather than keeping its own copy (verify/, the verification flow).
  specsJson = pkgs.writeText "upstream-specs.json" (builtins.toJSON (
    {
      mongo = { port = 27017; depends_on = [ ]; launcher = "upstream-mongo"; };
    }
    // lib.mapAttrs
      (name: spec: {
        inherit (spec) port;
        depends_on = spec.dependsOn or [ ];
        launcher = "upstream-${name}";
        # A module that knows better than a port probe says so here, and
        # anything standing the stack up uses it (verify/ reads this file).
        ready = spec.readyExec or null;
      })
      specs
  ));

  smoke = pkgs.writeShellApplication {
    name = "upstream-smoke";
    runtimeInputs = [ pkgs.python3 ];
    text = ''
      exec python3 ${./smoke.py} "$@"
    '';
  };
in
{
  inherit specs processCompose specsJson;
  packages = {
    upstream-stack = stack;
    upstream-smoke = smoke;
    upstream-mongo = mongo;
    upstream-specs = specsJson;
  }
  // lib.mapAttrs' (name: drv: lib.nameValuePair "upstream-${name}" drv) launchers
  // lib.mapAttrs' (name: drv: lib.nameValuePair "upstream-python-${name}" drv) pythons;
}
