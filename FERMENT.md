# Running the reference on a fermenter

A note for whoever picks up the x86_64 side of this repo's equivalence work.
Written 2026-11-28 from the ferment side. Facts about machines were checked on
that date; recheck anything that matters before acting on it.

## Why

PLAN.md has the amd64 box serve as a Nix remote builder, which makes the golden
recordings. That stays useful. [ferment](https://github.com/MatrixManAtYrService/ferment)
adds the next step: **stand up the whole upstream stack on that box (six
modules, the gateway, Mongo) next to the rewrite, walk both through the same
trial, and assert equivalence wherever it means something**. A per-module
recording can't cover some things, and this does:

- the gateway's own defaults (the `maxCumProb` 0.995 vs 0.999 finding);
- orchestration (expand-one, MCTS) against a stubbed, deterministic expander;
- whether a stack that was restarted, re-seeded or re-warmed still gives the
  same answers.

ferment runs a stack on a VM (a *fermenter*) with checkpoints (btrfs
snapshots), outbound calls that fail closed or are served from recordings, and
experiments written as arms of one flow, with predictions judged after the run.
Its "reference" and "candidate" arms can run on different fermenters: the
reference on the amd64 box, the candidate anywhere.

## Read first

All of these are on this machine.

| What | Where |
|---|---|
| How the experiment workflow works, one page per abstraction | `~/src/ferment/docs/wiki/README.md` (start here, then `workflow.md`) |
| Which ferment module does what | `~/src/ferment/AGENT.md` (the layout table) |
| What a consumer of ferment supplies | `~/src/ferment/docs/wiki/your-project.md`, `~/src/ferment/docs/lab-and-flow.md` |
| Creating, attaching to and removing fermenters (today's CLI) | `~/src/skills-ebb-ferment/skills/fermenter/SKILL.md` |
| Fermenters' VM split (control VM on real time, workload VM on the fake clock) | `~/src/ferment/docs/split-vms.md` |

The wiki's running example is this kind of work, a rewrite checked against the
system it replaces, so most of it applies directly:

| This repo's idea | ferment's |
|---|---|
| golden recording on amd64 | the `reference` arm, placed on a fermenter on the amd64 box (`across-fermenters.md`). Its trail is reused until something it depends on changes |
| candidate vs recording, `compare-templ-rel` | a `Same` prediction over a lens that canonicalizes SMILES, rounds scores to the tolerance and orders ties (`lenses.md`, "What the same means") |
| the comparator's three stages (provenance, model input, output) | three lenses read at the same milestone, or one milestone each, so a refutation names the stage that differs (`flows-and-milestones.md`) |
| `negative-templ-rel` | negative arms: the candidate with a deliberate fault, predicted `Differs` (`predictions.md`, "A negative arm") |
| tree search tested by properties | `Predicate` per arm. For sameness, a `FixedExpander` fake plus an expansion-count bound instead of wall-clock time (`outside.md`) |
| `diff-golden` across an upstream bump | two reference arms that differ only in the upstream pin |

## The machines

| Machine | What it is | Reach it |
|---|---|---|
| matrixtwin (this one, 192.168.90.110) | the workstation; agents run here. Little free disk | you're on it |
| **the amd64 box (192.168.90.13)** | Debian 13, x86_64, 32 CPUs, 125 GiB RAM, KVM. Lima runs fermenter VMs under qemu as the `ferment` user | `ssh ferment@192.168.90.13`, which works from here with `~/.ssh/id_ed25519` |
| matrixtoaster (192.168.90.120) | Mac mini, another Lima host (`toaster` in the config) | not needed here |
| matrixbook | the billing agent's VPN laptop | not needed here: nothing this repo uses is behind a VPN |

Things about the network that follow from this:

- **Fermenter VMs are reached only through an attach.** The client holds an ssh
  tunnel, jumping through the host (ProxyJump), and the fermenter's server
  appears on a local port (43004, 43014, ... one pair per attach). Nothing is
  exposed on the LAN.
- **VMs on the amd64 box have no egress of their own** (nftables denies the
  VMs' account). Outbound connections go through the attached client as an
  allowlisting proxy: the host entry's `outbound` list in
  `~/.config/ferment/config.toml`. A VM can therefore download only while
  someone is attached, and only from hosts on that list. That's another
  reason to put everything on the drive (below).
- The fake clock means TLS fails on the workload VM. Downloads, builds and
  anything else that needs real time happen on the control VM.

## skillet: what you must not disturb

Two fermenters live on the amd64 box, both from the billing project
(skills-ebb-ferment, worked on by another agent):

| Fermenter | VMs | Lima home | State |
|---|---|---|---|
| `skillet` | `skillet` (control, 6 CPU/8 GiB), `skillet-workload` (20 CPU/64 GiB/760 GiB) | `~/.lima` | free for other work, but its checkpoints matter |
| `skillet-b` | `skillet-b` (4/12 GiB), `skillet-b-workload` (10/40 GiB/850 GiB) | `/srv/ferment-b/lima` | **in use**: the billing agent's bug reruns. Don't touch |

skillet's checkpoints that must survive. The billing agent's own words,
condensed:

- **334–356**: the current seeded world (2,000 synthetic merchants after the
  refit, on prod's 11-01 commits): empty databases, configured, onboarded, the
  10-01 cycle, 11-01 opened, then one checkpoint before each job up to 356.
  Every billing performance experiment restores its entry from here.
  Rebuilding them takes 4–5 hours.
- **273** `report-browser-all-checks`: where the report-browser work resumes.
- **260** `loaded-na-2026-11-03` and **259** under it: the fallback for 273.
  260 is also on the shelf as a delta on top of 259, so both stay.

Rules:

- **Don't delete, prune or adopt any checkpoint on skillet.** The cleanup of
  what can go (274–333, 268/270/272, the before-restore snapshots, 8–21, 2,
  203, 205, 208, 261–266) is the billing agent's, and the order matters for
  shelf deltas. If you need the space, ask the user to have it done.
- **Don't self-deploy or redeploy skillet's server.** It runs the billing
  project's server, and that's what knows its checkpoints' stages.
- **Don't touch `/srv/ferment-a-shelf` (skillet's shelf) or `/srv/ferment-b`.**
  Both are separate NVMe drives holding the billing project's long-term data.
- **Don't edit the `[fermenter]` table, `[hosts.skillet]` or
  `[hosts.skillet-b]`** in `~/.config/ferment/config.toml`. The billing agent
  creates fermenters from them. Adding a new `[hosts.NAME]` table is fine.
- Restoring other checkpoints, applying other stacks, or stopping and
  starting the VMs don't harm what's kept: the billing experiments restore
  their own entry and apply their own stack first.

## Getting a fermenter for this work

**The host is full.** skillet (72 GiB) and skillet-b (52 GiB) together hold
~114 of its 125 GiB, so a third fermenter won't fit while both run. Of the two
ways to get capacity, the first is recommended:

### Recommended: park skillet, make your own fermenter in its place

1. **Ask the user first.** Stopping skillet is theirs to approve, and the
   billing agent should know.
2. Stop both of skillet's VMs. This keeps their disks, so the checkpoints
   survive, and skillet has no delete-me date (`delete_after: null`):

   ```bash
   ssh ferment@192.168.90.13 '~/.local/share/ferment/lima/bin/limactl stop skillet-workload skillet'
   ```

3. Create a fermenter of your own in a separate Lima home, so its instances
   can't collide with skillet's, from a new host entry
   (`~/.config/ferment/config.toml`). Same machine, different home, and the
   drive's directories as its caches:

   ```toml
   [hosts.amd64-askcos]
   provider = "lima"
   host = "ferment@192.168.90.13"
   limactl = "/home/ferment/.local/share/ferment/lima/bin/limactl"
   lima_home = "/home/ferment/lima-askcos"          # VM disks: the internal NVMe (~478 GiB free on /)
   cache_root = "/srv/ferment-askcos/cache"          # caches: the USB drive (below)
   cpus = 20
   memory_gib = 56
   disk_gib = 300
   control_cpus = 6
   control_memory_gib = 12
   control_disk_gib = 120
   vm_type = "qemu"
   image = "/home/ferment/.local/share/ferment/images/nixos-lima-v0.2.2-x86_64.qcow2"
   qemu = "/home/ferment/.local/share/ferment/qemu-wrap/bin/qemu-system-x86_64"
   outbound = ["cache.nixos.org", "channels.nixos.org", "releases.nixos.org", "github.com",
               "api.github.com", "codeload.github.com", "gitlab.com", "conda.anaconda.org",
               "repo.anaconda.com", "pypi.org", "files.pythonhosted.org", "www.dropbox.com",
               "dl.dropboxusercontent.com", "registry.npmjs.org"]

   [hosts.amd64-askcos.cache_locations]
   shelf = "/srv/ferment-askcos/shelf"
   ```

   The sizes are suggestions within what parking skillet frees. The
   `outbound` list is a starting point from the URLs in `nix/`. Expect to add
   the hosts conda, pip and the weight downloads redirect to; a host that
   isn't on the list is refused by the attach's proxy, so a download that
   hangs or fails during a build usually means one is missing.

4. Switching back is the same in reverse: stop your VMs
   (`LIMA_HOME=/home/ferment/lima-askcos limactl stop ...`), then
   `limactl start skillet && limactl start skillet-workload`. On boot,
   skillet's server puts its fake clock back and re-applies its keys.

### Alternative: work on skillet itself

That means running your stack under the billing project's server, whose
recipes and apply step are billing-shaped (`skills-ebb-ferment/ebb_ferment/recipes.py`),
and your workload would share skillet's volume with the checkpoints that
must survive. Only worth it for a quick look. Don't redeploy its server
for it.

## What's not there yet

Read this before planning. ferment's experiment layer (`ferment.flow`,
`ferment.lab`) is a library. These gaps sit between it and a running
experiment for this repo:

1. **ferment has no CLI and no fermenter bootstrap of its own.** Creating a
   fermenter, deploying its server and attaching are done today by
   skills-ebb-ferment's `ebb-ferment fermenter create --host NAME` and
   `ebb-ferment attach NAME`. Those deploy the *billing* server (with
   ferment's core inside it). So either
   - lift the generic part (create, deploy a server you name, attach) into
     ferment, which is the right home for it but is a change to ferment the
     user should agree to first; or
   - write this repo's own thin consumer: a server module (ferment's
     `create_app` plus `ferment.experiments.experiments_router` plus a
     `proxy_router("/gateway", ...)` so lenses reach the gateway), recipes for
     the modules, and a CLI that sends scripts.

   Using skills-ebb-ferment's `fermenter create` as-is to get VMs up is
   reasonable for a first look. It creates fermenters with the caches listed
   in the shared `[fermenter]` table (`maven`, `nix`, `data`, `shelf`), which
   you must not edit, so live inside those names (see the drive layout).
2. **Checkpoints cover only the volume's `dirs`.** The volume is built for
   MySQL's data dir but snapshots any directories configured as its `dirs`, in
   one instant (`ferment/volume.py`). Put Mongo's `dbpath` there, or a
   checkpoint won't include the reference data.
3. **Caches mount into the control VM only, never the workload VM.**
   Software reaches the workload VM by `nix copy` from the control VM, and
   build artifacts are pushed to its agent by content hash. The conda
   environments `nix/upstream` resolves at first run into
   `$ASKCOS_AMNESIC_STATE` would be resolved on the control VM. They're of no
   use to the workload VM unless they're built as Nix store paths, or shipped
   across. Decide that early: it decides what the drive holds.
4. **Long steps need the control VM's Airflow, which ferment doesn't
   install** (`docs/wiki/your-project.md`). Loading Mongo or converting
   weights at upstream's pins may need it. Short work doesn't.
5. **The reference trail is reusable only while its fermenter (or a shared
   shelf) is reachable.** The hub pins blobs but not claims yet
   (`docs/wiki/across-fermenters.md`).
6. **Architecture isn't checked per arm.** Have the reference stack's
   `deploy()` refuse a non-x86_64 fermenter with
   `ferment.lab.outcome.NeedsChange` (`docs/wiki/needs-and-requirements.md`).

## The USB drive

The user is attaching a 1 TB USB drive to the amd64 box for this work. The
goal: **this repo plus that drive hold everything needed to resume without
fetching from the internet.** That way nothing depends on a fermenter's VM
disk surviving, unlike the billing work, which relies on skillet's checkpoints.

### How ferment uses a drive

A Lima host directory becomes a *cache*. It's mounted writable into the
control VM at `/mnt/ferment-cache/<name>` and kept when the VM goes away.
Each cache lives at `cache_root/<name>` on the host, unless `cache_locations`
names another directory for it (`ferment/vm/lima.py`, `ferment/vm/base.py`).
ferment itself uses these names:

| Cache | Holds | Used by |
|---|---|---|
| `nix` | a signed binary cache for the VMs' software | deploy (so a new fermenter's closures come from the drive, not cache.nixos.org) |
| `data` | data fragments by sha256, and dataset manifests | `ferment.data`, `ferment.server.data` (`data_root`) |
| `shelf` | long-term objects: `store/` (blobs and claims, `ferment.blobs`), `snapshots/` (checkpoints archived as streams, deltas relative to their parent), `datasets/`, `results/` | `ferment.shelf`, `ferment.lab.store.local()` (which prefers `shelf/store` when there's a shelf) |

`maven` is the billing stack's and does nothing here.

### Preparing it (on the amd64 box, needs sudo, and the user's go-ahead)

The box's other data drives are ext4, mounted by label with `nofail`, owned by
`ferment`. Do the same:

```bash
lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT,LABEL,TRAN,MODEL   # find the USB disk: TRAN=usb
# DESTRUCTIVE, and only on the disk you just identified. nvme0/1/2 are the system and the billing drives.
sudo mkfs.ext4 -L ferment-askcos /dev/sdX
sudo mkdir -p /srv/ferment-askcos
echo 'LABEL=ferment-askcos /srv/ferment-askcos ext4 defaults,noatime,nofail 0 2' | sudo tee -a /etc/fstab
sudo mount /srv/ferment-askcos && sudo chown ferment:ferment /srv/ferment-askcos
mkdir -p /srv/ferment-askcos/{cache/nix,cache/data,cache/maven,shelf,mirrors}
```

`nofail` lets the box boot without the drive. A fermenter whose cache
location is missing then gets an empty directory instead, so check the mount
before creating or starting one.

If the drive is a spinning disk, keep VM disks off it (as in the host entry
above). Caches and blobs are fine on it. If it's an SSD you could put
`lima_home` there too, but the internal NVMe has room.

### What goes on it

Everything the repo doesn't hold that a resume would otherwise download:

| What | Where on the drive | How it gets there |
|---|---|---|
| The VMs' Nix closures, and this repo's derivations (RDKit WASM builds, ONNX conversions, upstream module envs if built as Nix) | `cache/nix` | deploy populates it, and builds on the control VM push to it |
| Upstream source at its pins (askcos2_core, the module repos, the Vue frontend) | `mirrors/` as bare git repos, and through ferment's source bundles | mirror once while online. Pins live in `flake.lock` |
| Model weights and template files (the Dropbox downloads) | `shelf/store` as blobs (`ferment.lab.store.keep`), named by sha256 | one fetch step, then flow fields typed `Ref` with a `Blob` requirement |
| Mongo's seeded collections (buyables, templates, ...) | `shelf/store` as one export blob per collection set | export once from a seeded reference stack, then load from the blob in a stage keyed by the loader's own stack (`docs/wiki/stages.md`) |
| conda and pip downloads, if the modules stay conda-resolved | `cache/data/conda`, `cache/data/pip` (pkgs dirs) | point micromamba's `pkgs_dirs` and pip's cache there on the control VM |
| Egress recordings (anything the stack calls out to during a run) | the fermenter's egress cache, exported to `shelf/` | precache while attached and online, then runs fail closed on misses |
| Checkpoints worth keeping past a fermenter (a warmed reference, say) | `shelf/snapshots` | the server's checkpoint archive. Keep each chain whole: they're deltas |
| Golden recordings and corpora | **the repo** (already committed) | as now |

The test of whether it worked: remove the fermenter, create a fresh one on
the same host entry with `outbound = []`, and reach the reference arm's
`warm` milestone with nobody online. Whatever it fails to fetch is what's
still missing from the drive.

## Open decisions for the user

- Park skillet (recommended above), or squeeze in alongside it?
- For the fermenter layer: lift a generic create, deploy and attach into
  ferment, or build a thin consumer in this repo?
- Build the upstream module environments as Nix store paths (offline, and
  copyable to the workload VM) instead of conda-at-first-run?
