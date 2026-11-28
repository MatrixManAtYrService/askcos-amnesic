# Native upstream working set: six module services, the gateway and Mongo,
# run as bare processes under process-compose.
#
# This is the phase 0 "runnable for local use" stack, not the golden reference.
# Environments are resolved by micromamba and pip at first run and kept in a
# state directory, so they are not reproducible derivations. Phase 2 replaces
# them with pinned x86_64-linux derivations for golden outputs.
{ pkgs, lib, inputs }:
let
  weights = import ../weights { inherit pkgs; };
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

  launcher = name: spec: pkgs.writeShellApplication {
    name = "upstream-${name}";
    runtimeInputs = [ pkgs.micromamba pkgs.coreutils ] ++ (spec.runtimeInputs or [ ]);
    text = ''
      ${prelude name spec}
      exec ${spec.start}
    '';
  };

  # Run a Python script inside a module's own environment, with the module's
  # pinned source importable. Used to record what upstream's RDKit does.
  pythonIn = name: spec: pkgs.writeShellApplication {
    name = "upstream-python-${name}";
    runtimeInputs = [ pkgs.micromamba pkgs.coreutils ];
    text = ''
      ${prelude name spec}
      exec python "$@"
    '';
  };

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
          readiness_probe = portProbe spec.port;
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

  smoke = pkgs.writeShellApplication {
    name = "upstream-smoke";
    runtimeInputs = [ pkgs.python3 ];
    text = ''
      exec python3 ${./smoke.py} "$@"
    '';
  };
in
{
  inherit specs processCompose;
  packages = {
    upstream-stack = stack;
    upstream-smoke = smoke;
    upstream-mongo = mongo;
  }
  // lib.mapAttrs' (name: drv: lib.nameValuePair "upstream-${name}" drv) launchers
  // lib.mapAttrs' (name: drv: lib.nameValuePair "upstream-python-${name}" drv) pythons;
}
