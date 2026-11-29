# verify: the verification flow

This directory answers one question: **does the port still agree with upstream?**
It stands upstream's own stack and this repo's port up on a Linux machine, walks
both through the same trial, and compares what they produce.

**You do not need any of this to build or run askcos in a browser tab.** It has
a flake of its own so that the repo's top-level flake — and `nix flake check` —
never evaluate it. Reach for it when an upstream version moves, or when you want
the reference that a laptop cannot produce: upstream's own `rdchiral_cpp` pin, on
x86_64.

The design, the machines, and the decisions behind both are in
[../FERMENT.md](../FERMENT.md). The framework underneath is
[ferment](https://github.com/MatrixManAtYrService/ferment), pinned in
`flake.lock`.

## What it does today

Increment 1 of the ladder in FERMENT.md: setup and teardown, automated. A
*fermenter* is a VM that holds ferment's server, a btrfs volume that checkpoints
are snapshots of, and upstream's stack as process-compose processes.

```
nix run ./verify# -- fermenter create askcos --host amd64-askcos
nix run ./verify# -- attach askcos            # hold this open in a terminal
nix run ./verify# -- stack up askcos          # build upstream's launchers, run them
nix run ./verify# -- board askcos             # what's ready, what's still starting
nix run ./verify# -- gateway askcos /api/...  # one request, through the server
nix run ./verify# -- checkpoint askcos "seeded"
nix run ./verify# -- stack down askcos        # stop it; the volume stays
nix run ./verify# -- fermenter rm askcos      # the VM and its disk, gone
```

The VM has no egress of its own, so anything that fetches has to run while
`attach` is holding the proxy: the first `fermenter create`, and the first
`stack up`, which resolves upstream's six conda environments (minutes,
gigabytes). After that the VM works detached.

Teardown has three grains, coarsest last: restore a checkpoint, `stack down`,
`fermenter rm`. The second keeps the volume, so the next `stack up` starts warm.

## How the stack gets built

Upstream's processes are the launchers this repo's *own* flake already builds
(`nix/upstream/`), and the list of what exists comes from the flake as data
(`nix build .#upstream-specs`), so a module added upstream appears here without
this directory changing. A deployment records the commit it was built from and
each launcher's store path; `stack show` prints it.

`$ASKCOS_AMNESIC_STATE` on the VM is a directory on the btrfs volume, and
upstream puts both its conda environments and Mongo's dbpath under it. So one
snapshot captures the slow-to-make state in full, and a restore puts back a
consistent pair.

## Layout

```
flake.nix            ferment (pinned) + nixpkgs; the client CLI, the VM's envs
askcos_verify/
  settings.py        config defaults, ports, where things live on the VM
  cli.py             create, attach, stack up/down, board, gateway, checkpoint
  server.py          the VM's server: ferment's app, /askcos/stack, /gateway
  agent.py           the workload agent: the volume, process-compose
  stack.py           what runs: the launchers, from the flake's own data
vm/bootstrap.sh      runs on the VM after a push: build, then start two units
```

Still to come, in this order: the candidate (the page plus a headless browser)
as a second stack; the first experiment, with upstream and the port as arms of
one flow; the reference-data export; tree search against a stubbed expander.
FERMENT.md's increment table is the running list.

## Working on it

```
nix develop ./verify         # the server env, ruff, ssh
python -m askcos_verify.cli --help
ruff check askcos_verify --select E,W,F,I,UP,B,SIM --line-length 120
```

`fermenter deploy NAME` pushes this checkout and restarts the VM's units, so an
edit here is one command away from running there. `--ferment-src ~/src/ferment`
pushes a ferment checkout too, for co-developing the two.
