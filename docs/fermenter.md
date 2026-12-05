# Running the verification flow on a fermenter

The verification flow in [`verify/`](../verify/README.md) answers one
question: does the port still agree with upstream? It needs upstream's whole
stack running (six modules, the gateway, Mongo), which is slow to stand up and
only meaningful on x86_64 Linux, where upstream's own pins exist. It runs that
stack on a *fermenter*: a VM managed by
[ferment](https://github.com/MatrixManAtYrService/ferment), a separate public
project pinned in `verify/flake.lock`.

You do not need any of this to build or run askcos in a tab.

This page is how to use one. What each experiment measures and what it found
is in [`verify/README.md`](../verify/README.md) and
[`docs/equivalence/`](equivalence/).

## What a fermenter gives this work

| Feature | Use here |
|---|---|
| Checkpoints (btrfs snapshots of the workload's volume) | The main reason. Resolving upstream's conda environments and seeding Mongo take tens of minutes; both are checkpointed, so later runs start warm. |
| Egress that fails closed | The VM has no outbound network of its own. Anything it fetches goes through an attached client's allowlist. |
| Experiments as stages with judged predictions | A run states what it expects, the fermenter runs it unattended, and the report says which claims held. |
| A faked clock, split VMs | Off. Nothing in the retro working set reads the date, so the fermenter is one VM on real time. |

Teardown cannot leak: processes that outlive a stack on a laptop cannot
outlive a VM.

## What you need

- A machine that can host the VM. Upstream's reference only means something on
  x86_64 Linux with KVM; ferment's own documentation covers preparing a host.
  Size it for the stack: 16 or more CPUs, 48 GiB of memory and 300 GiB of disk
  have been enough.
- A host entry in `~/.config/ferment/config.toml` on the machine you work
  from. The shape:

  ```toml
  [hosts.my-host]
  provider = "lima"
  host = "USER@HOST"                 # how to reach the machine that runs the VM
  limactl = "/path/to/limactl"
  lima_home = "/path/to/lima-home"   # where the VM's disks live
  cache_root = "/path/to/cache"      # a nix mirror and other things nix can make again
  cpus = 16
  memory_gib = 48
  disk_gib = 300
  vm_type = "qemu"
  image = "/path/to/nixos-lima-x86_64.qcow2"
  outbound = ["cache.nixos.org", "tarballs.nixos.org", "channels.nixos.org", "releases.nixos.org",
              "github.com", "api.github.com", "codeload.github.com", "objects.githubusercontent.com",
              "raw.githubusercontent.com", "gitlab.com", "conda.anaconda.org", "repo.anaconda.com",
              "fastdl.mongodb.org", "download.pytorch.org", "huggingface.co", "cdn-lfs.huggingface.co",
              "pypi.org", "files.pythonhosted.org", "www.dropbox.com", "dl.dropboxusercontent.com",
              "uc*.dl.dropboxusercontent.com", "registry.npmjs.org", "extensions.duckdb.org"]

  [hosts.my-host.cache_locations]
  shelf = "/path/to/shelf"
  ```

- The reference data (upstream's Mongo collections) somewhere `data push` can
  read it from. See "Reference data" below.

If the host is shared with other fermenters, give this one its own
`lima_home` so its instances cannot collide with theirs, and leave theirs
alone.

## The commands

Everything goes through the flake in `verify/`, from the repository root:

```
nix run ./verify# -- fermenter create askcos --host my-host
nix run ./verify# -- attach askcos              # hold this open in a terminal
nix run ./verify# -- fermenter deploy askcos    # push this checkout, restart the server
nix run ./verify# -- stack up askcos            # build upstream's launchers, run them
nix run ./verify# -- board askcos               # what is ready, what is still starting
nix run ./verify# -- experiment run askcos verify/experiments/NAME.py [--param name=value]
nix run ./verify# -- experiment ls askcos
nix run ./verify# -- experiment log askcos N --follow
nix run ./verify# -- experiment show askcos N
nix run ./verify# -- fermenter ssh askcos -- COMMAND
nix run ./verify# -- stack down askcos          # stop it; the volume stays
nix run ./verify# -- fermenter rm askcos        # the VM and its disk, gone
```

Teardown has three grains, coarsest last: restore a checkpoint, `stack down`,
`fermenter rm`.

## Attach, and what gets refused

The VM fetches nothing by itself. `attach` holds a proxy open from your machine
and serves what the VM asks for, if the host is on the entry's `outbound`
list. So anything that downloads has to run while an attach is held: the first
`fermenter create`, the first `stack up` (which resolves upstream's conda
environments), and any stage that runs `nix build` at a new commit.

- One attach per fermenter. Start it where you can see it; a second is told the
  pid of the first.
- A build that fails with `curl: (22) ... 403` was refused, not broken. The
  attach prints every host it turned away; add it to `outbound` and resubmit.
  The list is re-read while the attach is held.
- An experiment belongs to the fermenter, not to the terminal that started it.
  It runs in a unit of its own on the VM, so Ctrl-C stops watching and nothing
  else, and it survives your machine leaving the network. A stage that needs to
  fetch will fail while nothing is attached; one that does not carries on.

## Deploys, commits and stages

`fermenter deploy` sends the current checkout at its commit. An experiment's
stages are checkpointed and keyed by what they depend on:

| Stage | Keyed by | Cost when it has to run |
|---|---|---|
| upstream's stack up | the derivations of upstream's launchers | minutes to tens of minutes |
| reference data seeded | the stack it was seeded on, and the data's digests | about twenty minutes for the `bkms` profile |
| an experiment's own stages | the commit | whatever the experiment computes |

So a commit that touches only the port, a lens or a document restores the
stack and the seed and pays only for its own stages. A commit that changes what
upstream runs pays for all three once.

Because an experiment's stages are keyed by commit, a change to how answers
are *compared* would otherwise recompute every answer. The memo described in
[`verify/README.md`](../verify/README.md#iterating-without-paying-for-everything-again)
keeps the expensive answers under the hash of what made them. Iterate on kept
answers; take a result from a run with `--param fresh=true`.

Two things to know about checkpoints:

- Every run restores an earlier checkpoint to get back to the seeded state.
  Anything a stage wrote to the volume after that checkpoint is gone on the
  next run, so outputs that must outlive a rollback go under `state/`, beside
  the recordings, and not on the volume.
- The volume has to hold both Mongo's data and the state directory the conda
  environments resolve into, or a checkpoint captures neither.

## Reference data

Upstream's reference collections are large and under their own licences, so
they are not in this repository. They are kept as files with a manifest of
names and digests, and `data push` streams them into the fermenter. The seeding
stage loads them with pymongo and is keyed on the manifest entries it loaded,
so a restored checkpoint says which data it holds and a run with different
data is a different stage.

`verify/README.md` lists the profiles (which collections an experiment needs)
and the commands.

## Where things are on the VM

| What | Where |
|---|---|
| This repository, at the deployed commit | `~/ferment/src/askcos2_amnesic` |
| Service logs | `~/ferment/state/logs/*.log` |
| Recordings and reports, by experiment and commit | `~/ferment/state/recordings/` |
| Kept answers | `~/ferment/state/memo/` |

`fermenter ssh askcos -- cat PATH` is the way to bring a report or a recording
back.

## Upstream, made a better thing to compare against

The stack on the fermenter is upstream's code at upstream's pins, with its
timing changed and nothing else: per-module request deadlines are removed and
the model server's response timeout is raised (`nix/upstream/modules.nix`).
With them in place a slow expansion became a silent dead end, and how many did
depended on the load on the host. The comparison asserts that answers agree;
it does not try to preserve how long they take.

## Fermenters are disposable

Nothing on a fermenter is the only copy of anything that matters. The stack is
built from `flake.lock`, the reference data is pushed from files kept
elsewhere, and reports are copied off or reproduced by a rerun. Losing one
costs the time to seed it again.
