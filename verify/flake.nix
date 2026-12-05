{
  description = "askcos2_amnesic verification flow: upstream and the port, side by side, under ferment";

  # A flake of its own, on purpose. Nobody who only wants askcos in a browser
  # tab should have to evaluate ferment, so the repo's top-level flake knows
  # nothing about this directory. See ../docs/fermenter.md.
  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";
    # Sources only: ferment is a library, built here against nixpkgs' python
    # rather than its own uv lock, so the VM's closure comes from the binary
    # cache (and from the drive's `nix` cache) instead of PyPI.
    ferment = {
      url = "github:MatrixManAtYrService/ferment";
      flake = false;
    };
  };

  outputs = { self, nixpkgs, ferment }:
    let
      lib = nixpkgs.lib;
      # darwin: the client (this laptop). x86_64-linux: the fermenter's VM, and
      # the only place upstream's own pins install.
      systems = [ "aarch64-darwin" "x86_64-linux" "aarch64-linux" ];

      forAllSystems = f: lib.genAttrs systems (system: f (import nixpkgs { inherit system; }));
    in
    {
      packages = forAllSystems (pkgs:
        let
          py = pkgs.python312Packages;

          fermentPkg = py.buildPythonPackage {
            pname = "ferment";
            version = "0.1.0";
            src = ferment;
            pyproject = true;
            build-system = [ py.hatchling ];
            dependencies = with py; [
              fastapi
              httpx
              pymysql
              pyyaml
              rich
              structlog
              tomli-w
              typer
              uvicorn
            ];
            # uvicorn[standard]'s extra, and the lab group's `ty`, are asked for
            # by name in pyproject.toml; what is here is what the flow needs.
            dontCheckRuntimeDeps = true;
            doCheck = false;
            pythonImportsCheck = [ "ferment" "ferment.vm.lima" ];
          };

          # The client: create, deploy, attach, send experiments. No pyarrow,
          # so a laptop builds it in seconds.
          clientEnv = pkgs.python312.withPackages (_: [ fermentPkg ]);

          # The fermenter's VM: the server, the workload agent, and
          # `ferment.lab`, which reads experiments and writes pages.
          serverEnv = pkgs.python312.withPackages (ps: [
            fermentPkg
            ps.markdown-it-py
            ps.pyarrow
            ps.pydantic
            ps.pymongo
            # The runner lints and type-checks an experiment script before it
            # runs anything (ferment.lab.checks), and looks for both *beside
            # this Python* rather than on PATH — so they have to be in this
            # environment, not in vmRuntime. `ty` is a plain binary, which
            # `toPythonModule` is enough to get linked into the env's bin.
            # Worth the two: a misspelt field then fails in seconds instead of
            # after a WASM compile.
            ps.ruff
            (ps.toPythonModule pkgs.ty)
          ]);

          # What the VM's units need on PATH: process-compose (the workload
          # supervisor drives it), btrfs-progs (checkpoints are snapshots),
          # and git (a deployment records the commit it was built from).
          vmRuntime = pkgs.buildEnv {
            name = "askcos-verify-vm-runtime";
            paths = with pkgs; [
              process-compose
              btrfs-progs
              git
              coreutils
              bashInteractive
              curl
            ];
          };

          # The sources, as the store sees them: what the CLI wrapper imports.
          # On the VM the code is imported from the pushed checkout instead, so
          # a `deploy` applies an edit without a rebuild.
          sources = pkgs.runCommand "askcos-verify-src" { } ''
            mkdir -p $out
            cp -R ${./askcos_verify} $out/askcos_verify
          '';
        in
        {
          default = self.packages.${pkgs.stdenv.hostPlatform.system}.askcos-verify;

          inherit fermentPkg clientEnv serverEnv vmRuntime;

          askcos-verify = pkgs.writeShellApplication {
            name = "askcos-verify";
            runtimeInputs = [ pkgs.openssh pkgs.rsync pkgs.git ];
            text = ''
              export PYTHONPATH=${sources}''${PYTHONPATH:+:$PYTHONPATH}
              exec ${clientEnv}/bin/python -m askcos_verify.cli "$@"
            '';
          };
        });

      apps = forAllSystems (pkgs: {
        default = {
          type = "app";
          program = "${self.packages.${pkgs.stdenv.hostPlatform.system}.askcos-verify}/bin/askcos-verify";
        };
      });

      devShells = forAllSystems (pkgs: {
        default = pkgs.mkShell {
          name = "askcos-verify";
          # The client env plus the tools the VM side wants, so the CLI can be
          # run straight from the checkout: python -m askcos_verify.cli
          packages = [
            self.packages.${pkgs.stdenv.hostPlatform.system}.serverEnv
            pkgs.python312Packages.pytest
            pkgs.ruff
            pkgs.openssh
            pkgs.rsync
          ];
          shellHook = ''
            export PYTHONPATH=$PWD''${PYTHONPATH:+:$PYTHONPATH}
          '';
        };
      });
    };
}
