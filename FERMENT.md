# Running the reference on a fermenter

A note for whoever picks up the x86_64 side of this repo's equivalence work.
Written 2026-11-28 from the ferment side. Facts about machines were checked on
that date; recheck anything that matters before acting on it.

Everything here concerns the **verification flow**, which exists to tell
whether the port still agrees with upstream when an upstream version moves.
It is not needed to build or run askcos in a tab, and it lives apart from the
rest of the repo for that reason (see "Where the consumer lives" below).
[ferment](https://github.com/MatrixManAtYrService/ferment) is a separate,
public project.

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

All of these are on this machine, in a checkout of
[ferment](https://github.com/MatrixManAtYrService/ferment) at `~/src/ferment`.

| What | Where |
|---|---|
| How the experiment workflow works, one page per abstraction | `~/src/ferment/docs/wiki/README.md` (start here, then `workflow.md`) |
| Which ferment module does what | `~/src/ferment/AGENT.md` (the layout table) |
| What a consumer of ferment supplies | `~/src/ferment/docs/wiki/your-project.md`, `~/src/ferment/docs/lab-and-flow.md` |
| Creating, attaching to and removing fermenters (today's CLI) | `~/src/skills-ebb-ferment/skills/fermenter/SKILL.md` |
| Fermenters' VM split (control VM on real time, workload VM on the fake clock) | `~/src/ferment/docs/split-vms.md` |
| A worked consumer, for shapes to borrow | `~/src/skills-ebb-ferment` (`ebb_ferment/server.py`, `ebb_ferment/cli.py`, `vm/bootstrap.sh`, `stacks/billing.py`). It belongs to the day job; most of it is billing-shaped. |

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

## The fermenter askcos wants

ferment's signature features each cost something, and askcos needs only some
of them. Decide this first, because it decides how much there is to build.

| Feature | For askcos |
|---|---|
| The faked clock | **Off: real time.** Nothing in the retro working set reads the date, and a search bounded by wall-clock time isn't made comparable by moving the clock — a stubbed expander and a bound on expansions is what makes it comparable (`outside.md`). Real time keeps TLS, conda, nix and the weight downloads working wherever they run. |
| Split VMs (control on real time, workload faked) | **One VM.** The split exists to keep builds and TLS away from the fake clock. With a real clock there's nothing to keep apart, and one VM is where the mounted caches are, so the conda environments can be resolved in the place that runs them. That's gap 3 below, gone. |
| Checkpoints | **The main prize.** Standing askcos up is slow in two places — resolving six conda environments, and seeding Mongo — and both are checkpointable, so every later arm starts warm. |
| Egress that fails closed | **Yes**, and already this repo's habit: every input is hash-pinned, and `nix flake check` runs in a sandbox with no network. |
| Flows, lenses, predictions | **Yes.** This is what replaces the hand-rolled comparator, and the reason to do any of it. |

If orchestration later wants a clock after all, a split faked fermenter is a
config change, not a rewrite: `fermenter create --split`.

## Two stacks, one pin

Everything both sides run is built by this repo's flake, and every upstream
repo is pinned in `flake.lock`. So a stack here is one repo at one commit plus
a list of build targets and run commands — none of ferment's multi-repo,
multi-index `Template` machinery is needed.

| Stack spec | Services | Built from |
|---|---|---|
| `Upstream` | mongo, gateway, and one process per module | `nix/upstream/modules.nix`, as `nix run .#upstream-stack` already arranges them |
| `Tab` | the page's static server, and a headless Chromium that drives it | `.#browser-page`, plus the headless runner PLAN.md 2c says is missing |
| `Node` | the candidate under node, as the harness runs it today | `.#chem`, `.#modules-wasm`, `.#template-relevance-bkms` |

`Node` earns its place: browser-against-node is a comparison this repo already
makes (`diff-digest`), it is the arm that can run on a laptop fermenter, and it
isolates "the tab is wrong" from "the port is wrong".

`Upstream.requires()` returns `NeedsChange` on a fermenter that isn't x86_64,
which is the machine-readable form of the warning README.md gives in prose.

The repo travels as git: ferment pins commits and an attached client mirrors
and bundles them, so the arms pin `askcos_amnesic` at a commit through the
`local` remote (`matt.rixman@192.168.90.110:…/git/askcos_amnesic`). Upstream's
own repos never go through ferment — nix fetches them from `flake.lock`, through
the attach's outbound allowlist.

## What is a build, and what is a stage

ferment builds on real time, cached per (repo, commit, command). Stages are
checkpointed and keyed by their arguments. The slow parts of askcos belong on
the stage side:

| Work | Where | Why |
|---|---|---|
| The page, the WASM module, the ONNX graphs | a build | pure, and cached twice over — by nix, and by ferment per commit |
| Resolving the six conda environments into `$ASKCOS_AMNESIC_STATE` | a stage, `provisioned`, `checkpoint=True`, keyed by the module pins and not by the arm's stack | minutes and gigabytes, identical for every arm, and it needs egress: do it once, while someone is attached |
| Seeding Mongo | a stage, `seeded`, `checkpoint=True`, from a blob (`data: Ref`) | so both arms demonstrably start from the same reference data (`across-fermenters.md`) |
| Loading models (TorchServe, the ONNX sessions) | a stage, `warm`, `checkpoint=True` | it's where "a service reports a different model" shows, and it's slow |

One consequence to get right early: **the volume's `dirs` must hold Mongo's
dbpath *and* `$ASKCOS_AMNESIC_STATE`**, or a checkpoint captures neither the
reference data nor the environments (gap 2 below).

## Flows

| Flow | Milestones | What it answers |
|---|---|---|
| `flows/module.py` — one module, both implementations | `provisioned`, `seeded`, `warm`, `answered`, `fed` | The comparison phase 2 does today, with upstream's *own* `rdchiral_cpp` on the reference side. `fed` observes what the model was actually given, which is the stage the current comparator calls stage 2 |
| `flows/retro.py` — one retro step through the gateway | `warm`, `answered` | What a per-module recording can't see: the gateway's own defaults, such as `maxCumProb` 0.995 against the handler's 0.999 |
| `flows/tree.py` — expand-one and MCTS | `warm`, `expanded`, `searched` | Orchestration, against a deterministic stubbed expander: `Same` over the deterministic part, `Predicate` over route properties |
| `experiments/export_refdata.py` — a chore, no arms | — | Seed Mongo on the reference stack once, export each collection as a blob, keep it on the shelf. That blob is the `data: Ref` both arms start from, and the input phase 3 turns into Parquet |

## Lenses: the harness that exists, mapped

Most of the comparison is already written; it moves rather than being invented.

| Today | Becomes |
|---|---|
| `golden/templ_rel_bkms_metabolic.json`, recorded by `nix run .#golden-templ-rel` | the reference arm's trail, with its readings as blobs. The committed recording **stays** (below) |
| `compare_templ_rel.mjs` stage 1, provenance | not a lens: an invariant of the candidate stack, which keeps it as one of its own tests |
| stage 2, the model input | a `ModelInput` lens, with `Same(ModelInput)` predicted |
| stage 3, the output | an `Answers` lens, with the tolerance, the tie order and the cut-off rule inside the lens, per `lenses.md` |
| the one allowed difference, a template at the cumulative-probability cut | the lens keeps the items above the cut and how many there were, which is the row `lenses.md` gives for exactly this |
| template rank numbers, which are float-tie sensitive | a `Ranks` lens of its own, so a shifted rank refutes nothing about the answers |
| `negative_templ_rel.py`'s seven perturbations | seven negative arms: a candidate stack with a `fault=` field, each predicted `Differs` |
| `diff_digest.py`, browser against node | two arms, `Tab` and `Node`, with `Same(Answers)` between them |
| `schema_check.py` | stays a flake check: it reads source, and needs no stack |
| `bench_templ_rel` | stays local, or becomes a `Trend`; it isn't equivalence |

Two rules carry over from what phase 2 learned, and both already match
ferment's advice: the tolerance goes in the lens, not the prediction; and a
lens must not change the workload, so the corpus is sent in a *stage* that
keeps the responses and the lens reads those.

**The committed goldens stay.** `nix flake check` has to keep working on a
laptop with no fermenter and no network. ferment adds the reference that cannot
be recorded here — upstream's real `rdchiral_cpp` pin on x86_64 — it doesn't
replace the recording.

## Setup and teardown

| Want | Command |
|---|---|
| A fermenter, with askcos on it | `askcos-ferment fermenter create --host amd64-askcos` |
| Push this checkout and restart the server | `askcos-ferment fermenter deploy NAME` |
| Watch it, and serve what it can't fetch | `askcos-ferment attach NAME` |
| Stand the upstream stack up | the `provisioned`/`seeded`/`warm` stages of any flow — or `experiment run` on the chore that stops at `warm` |
| Rewind to a known state | restore the checkpoint: seconds, and the data goes back with it |
| Stop the stack | through the server, which stops process-compose through the agent |
| Teardown | `askcos-ferment fermenter rm NAME` |

Teardown has three grains — restore, stop, delete — and the coarsest is
absolute. The mess this project hit locally, where process-compose survived
SIGTERM and TorchServe's java and the `expand_one` workers outlived the stack,
cannot outlive a VM. That alone is a reason to stop doing this on the laptop.

## Where the consumer lives, and why it stays out of the way

In **this** repo, because an arm pins this repo and the fermenter runs the
experiment scripts out of the checkout it was pushed. But off to one side,
under `verify/`, with a flake of its own:

```
verify/
  flake.nix           inputs: ferment (github:MatrixManAtYrService/ferment), nixpkgs
  flake.lock          where ferment is pinned
  askcos_verify/      settings, server, recipes, cli
  stacks/             Upstream, Tab, Node (StackSpec each)
  flows/              module.py, retro.py, tree.py
  lenses/             answers.py, modelinput.py, versions.py, mongo.py
  experiments/        templ_rel_matches.py, export_refdata.py, ...
  vm/bootstrap.sh     runs on the VM after a push: build the runtime, start the units
```

**Nobody needs ferment to run askcos in a tab.** It belongs to the
verification flow — the thing that answers "does the port still agree with
upstream?" when an upstream version moves — and most people will never run it.
So the top-level flake does not take ferment as an input and `nix flake check`
never evaluates it: the verification flow is its own flake, entered on purpose
(`nix run ./verify#askcos-verify -- ...`), and the top-level README says in one
line that it exists and points here.

Packaged with **nix, not uv**: this repo builds everything else that way, the
VM gets its closure from the box's own `cache/nix` instead of PyPI, and ferment
comes from `github:MatrixManAtYrService/ferment`, pinned in
`verify/flake.lock`. That drops most of what makes the worked consumer's
`vm/bootstrap.sh` long (Maven, a corp index, relays, monitoring): what's left
is a profile, two systemd units, and a health check.

## Increments

Each one ends somewhere useful, and only the third needs the amd64 box.

| # | What | Done when |
|---|---|---|
| 0 ✅ | Prerequisites: a host entry of my own, a nix cache on the box, upstream mirrored | `fermenter create` has somewhere to put a VM, and `outbound` lists what nix asks for. The drive turned out to belong on the laptop, not the box: see "The drive" below |
| 1a ✅ | The thin consumer, without askcos in it: settings, server (ferment's app + experiments + blobs), `vm/bootstrap.sh`, a CLI with create/deploy/attach/rm/experiment | `create` gives a VM whose board the CLI shows, and an experiment that does nothing runs on it and reports. Exercisable on any Lima host, including a Mac |
| 1b ✅ | askcos on it: recipes for mongo, the gateway and the six modules, the `provisioned`/`seeded`/`warm` stages, a `/gateway` proxy | the board shows the stack up and one retro request answers through the proxy. This is "setup and teardown of askcos, automated" on its own. Needs x86_64, so it needs the box |
| 2 ✅ | The candidate on the same fermenter: the page's server, a headless Chromium runner, the digest as a lens | the `Tab` arm answers the whole corpus with nobody attached |
| 3 ✅ | The first experiment: `templ_rel_matches`, arms `upstream` and `tab`, claiming `Same(ModelInput)` and `Same(Answers)` with the cumulative-probability cut applied first. The `node` arm and the seven negative arms are not built: the negative is a self-check over the committed recording, which costs milliseconds and runs first | the attribution gap PLAN.md defers is closed: the reference is upstream's own `rdchiral_cpp`, not pure-Python rdchiral |
| 4 ✅ | `data fetch`/`data push`/`seed_mongo`/`export_refdata`: upstream's seed data from the drive into Mongo and onto the shelf | both arms can start from one blob, and phase 3 has a reproducible input. **Done: 775,812 documents, 46.5 MB, `sha256:1ada60c0…`** |
| 5 ✅ | `tree_search_matches`, with the fake expander | phase 5's exit criterion is an experiment, not a judgement call. **The experiment is built, runs on the box and confirms** — upstream against itself, upstream against a perturbed copy of itself, and since runs 59 and 60 the ported search against upstream, on all six claims, over a buyables list and over the seeded catalogue. Since increment 4 the searches end on upstream's own 739,719 purchasable compounds rather than on a stop list in the file |
| 6 ✅ | The two leaf models the search calls, ported whole and compared against their own services: `scscore_matches` and `fast_filter_matches` | both confirm on the box. Neither needs the gateway, Mongo or any other module up, so they are the cheapest experiments here. What they added to the harness is the habit of comparing **upstream with itself first**: both modules implement their forward pass twice, and upstream disagrees with itself by 4.3e-7 and 8.9e-7 — the same order as the ports disagree with upstream |

**Increment 5's memory worry mostly dissolved, 2026-11-29.** It was expected
to need `expand_one` and `tree_search`, each with a conda environment and a
model-loading JVM. It needs neither. Upstream's MCTS asks the *gateway* for
one-step expansions, and the gateway asks whatever
`tree_search_expand_one`'s `custom_prediction_url` names — so the fake
expander replaces `expand_one` *and* `template_relevance` rather than adding
to them, and the arm runs on `mongo, gateway, mcts`. That is a smaller
working set than increment 3's. The box was unchanged through the whole
session: 40 GiB available, `skillet-workload` at 40.6 GiB and `skillet` at
7.8 GiB, neither touched. `mcts`'s own environment cost one first resolve of
about 10 minutes through the attach and is keyed on its spec, so later runs
reuse it across commits.

Where it stands, 2026-11-28: **1a and 1b are done.** On the `askcos`
fermenter, `stack up` builds upstream's launchers from a recorded commit and
runs mongo, the gateway and `template_relevance`; all three report ready, and

    POST /gateway/api/retro/template-relevance/call-sync
    {"model_name": "bkms_metabolic", "smiles": ["CC(=O)Nc1ccc(O)cc1"], ...}

answers **HTTP 200** with paracetamol's deacetylation at `template_rank` 1,
`template_score` 0.682, from `template_set` "bkms" — a real retrosynthesis
answer, out of upstream's own code, through the server's proxy, on the box.
`stack down` then leaves no process and no listening port, torchserve's JVM
included, and `checkpoint` captures the volume (`volume:data: ckpt-2`) with the
conda environments and Mongo's data in it, which is the part that costs an hour
of proxy-bound downloading to rebuild. With that volume in place a full
`stack down` + `stack up` reaches all three ready in **32 seconds** and answers
the same request identically (7 templates, rank 1 at 0.6821570992469788) — so
the expensive stage really is cached, and a flow can stop and start arms
without paying for it again.

One caveat to carry into increment 3: only three of the eight processes have
been exercised. The other five modules will each want their own first run with
the attach held, and probably their own additions to `outbound`. The model,
though, already lines up — the box serves `bkms_metabolic`, which is the
template set the committed golden (`golden/templ_rel_bkms_metabolic.json`,
7,195 entries, all `template_set: "bkms"`) was recorded against, so the
reference arm and the goldens agree without anything being refetched.

Getting 1b working cost **eight** distinct faults, none of which reproduce on a
Mac, all of them now in the gap list above (items 6 to 11) with the fix beside
them.

Only 1a and 2 can be built away from the box — the consumer's own plumbing, and
the candidate, which runs anywhere. Everything that stands upstream up needs
x86_64, so it needs skillet parked. Developing 1a on a Mac fermenter first is
still worth it: it separates "my CLI is wrong" from "askcos won't start here".

## The reference, recorded where it means something

Done, 2026-11-29. The attribution gap PLAN.md defers is closed, and the answer
is reassuring. With upstream up on the box, `nix/golden/upstream_inputs.py` ran
inside the module's own environment (`upstream-python-template_relevance`) and
`record_templ_rel.py` against the live service, merged into
`golden/templ_rel_bkms_metabolic.x86_64-linux.json` — 76 cases whose answers
come from upstream's real `rdchiral_cpp` and whose model inputs come from
upstream's own RDKit 2021.03.5, both on x86_64. Comparing it with the
recording made on the arm64 Mac:

| | |
|---|---|
| canonical SMILES | identical, 76/76 |
| fingerprint bits | **identical, 76/76** |
| templates applied | identical |
| ranks | identical |
| precursors per template | identical |
| scores | differ on 74/76, largest 7.0e-07 |

So the Mac's recording was trustworthy all along for everything except
float-level scores, and the fingerprint — the input the whole RDKit-version
worry was about — does not depend on the architecture. What the box adds is
provenance: the answers now come from the `rdchiral_cpp` pin this Mac cannot
install, which is what made the local recording "not the reference for template
application".

The committed file is named for the platform rather than replacing
`golden/templ_rel_bkms_metabolic.json`, because `nix/checks` names that one
exactly: swapping it would quietly change what every check compares against,
and the 1e-7 score differences are exactly the kind that move a tie-sensitive
rank number. It becomes the Upstream arm's data in increment 3, and the blob on
the shelf in increment 4.

## The comparison as an experiment, and the one difference it found

Done, 2026-11-29. `verify/experiments/templ_rel_matches.py` runs both arms on
the fermenter, in a systemd unit of its own, and judges claims it states before
it starts. Submitting it is one command and nothing has to stay connected:

    askcos-verify experiment run askcos verify/experiments/templ_rel_matches.py

**Not ferment's `ExperimentStructure`.** The structured form gives named arms,
trails, arm reuse by fingerprint and a `predict()` hook, but it needs a
`StackSpec`, and a `StackSpec.build()` must return at least one git service
pinned to a commit and built by a recipe. This repo arrives on the fermenter by
`push_dir` and is built by its own flake; its only remote is a local bare repo
on matrixtwin. Rather than invent a fetchable remote to satisfy the shape, the
arms are `@stage`s keyed on the pushed commit — which is what actually
identifies the code under test — and the claims are judged into the same
`ferment.flow.predict.Judgement` records a structured run would produce, by
`askcos_verify/compare.py`. If a published remote ever exists, the structure
becomes available without the claims changing.

**Cheapest stage first, and the cheapest one is the negative.** The first stage
compares the committed recording with itself (must confirm) and then with a
copy whose precursors have moved (must refute). It costs milliseconds and no VM
work, and it fails the run *before* anything is built. A harness whose checks
cannot fail reports every run as agreement, including the runs where the port is
wrong, so that is established rather than assumed. Then: upstream up
(checkpointed), upstream's answers, the logits, the WASM build, the headless
run, the comparison.

**The one difference is at the cumulative-probability cut, measured.** Upstream
on x86_64 against the tab arm on the same box: identical fingerprints 76/76,
and the answers differed in exactly one place — upstream's last kept template
for one molecule, which the tab arm's cut did not keep. The lens now applies
the rule `nix/checks/compare_templ_rel.mjs` has used since phase 2
(`askcos_verify/cut.py`): narrow each arm to the answers the cut cannot have
removed, and count what was set aside. **1 answer set aside, after which all 76
molecules agree exactly** — the same figure the flake check reports for the same
recording.

**The whole thing, on the box, judged.** Run 10 of `templ_rel_matches` on the
`askcos` fermenter: 76 molecules, **773 seconds**, every claim confirmed.

| pair | molecules | answers | ranks | set aside | scores |
|---|---|---|---|---|---|
| committed reference vs a fresh upstream recording | 76 | identical | identical | 1 each | 3,376 compared, worst **0** |
| upstream x86_64 vs the tab arm | 76 | identical | identical | 1 upstream, 0 tab | not recorded by the tab |
| upstream x86_64 vs upstream arm64 (the two committed recordings) | 76 | identical | identical | 1 each | 3,376 compared, worst **7e-07**, inside 1e-06 |

So the port's answers and upstream's own are the same answer, with one
template at the cut accounted for rather than argued about; upstream answers
today exactly what the committed reference recorded, to the last bit of every
score; and upstream on the two architectures differs only in float-level
scores, which is now a judged claim instead of a note in a commit message.

Deciding the cut needs the whole distribution, because it counts templates
that produced nothing, so a recording cannot carry it. `nix run
.#logits-templ-rel` recomputes the logits from the converted ONNX graph over
the fingerprints upstream recorded. That is a recomputation, not a reading of
upstream's own network, and the code says so: it is sound because the
conversion derivation checks the graph against PyTorch and because the two
arms' fingerprints are measured identical — an argument from two other checks,
not a measurement of upstream's cut.

Six things the box taught that a Mac could not:

- ferment's runner lints and type-checks an experiment script with ruff and
  `ty` taken from *beside the VM's Python*, and that environment had neither,
  so the first run failed with "needs a change" before doing any work. Both are
  in `serverEnv` now — and `ty` immediately found two real type errors in the
  script. Worth keeping rather than routing around: it is the "fails in
  seconds, not after a WASM compile" property, enforced by the framework. It
  earned its place twice the same night: the second time it refused a script
  that had been edited while a submit was in flight, so what arrived called a
  function that did not exist yet (`F821`, in about two seconds, instead of
  twenty-five minutes of recording followed by a `NameError`).
- the experiment's unit did not inherit the server's `$ASKCOS_AMNESIC_STATE`,
  so `nix run .#upstream-python-template_relevance` resolved a **second** copy
  of a multi-gigabyte conda environment under the default XDG path, where no
  checkpoint can capture it. Fixed in `askcos_verify/server.py`; the stray
  796 MB was removed.
- a module's own launcher puts the module's pinned source in the working
  directory, so every path handed to it must be absolute. A relative one is
  resolved against that source tree, and the only sign of it is `can't open
  file 'nix/golden/upstream_inputs.py'` — *after* the first half of the stage
  has spent twenty-five minutes asking upstream about 76 molecules.
  `nix/checks`'s own record runner passes `realpath` for this reason, which is
  the kind of detail that reads as noise until it costs an hour. The stage now
  also reuses a set of recorded answers that already covers the corpus, so a
  failure further down does not buy those twenty-five minutes twice.
- taking a `Handoff` from a stage puts the workload's *data* back; it does
  not promise that anything is listening. Snapshotting the volume stops and
  restarts the stack, so the stage that followed the checkpointed deploy met
  `ConnectionRefused` on its first molecule — a minute after the board had
  said "ready" about a process that was then restarted underneath it. Any
  stage that talks to the services now waits for them first, which costs one
  board read when they are already up.
- a `--follow` flag that defaulted to on had no `--no-follow`, which only
  matters when something other than a person drives the CLI.
- **restoring a checkpoint rewinds the VM's clock**, and the rewind
  accumulates. After a night of runs the guest was 5 minutes 10 seconds behind
  real time (`fake_offset: -316 s` on the board), and one report came back
  with `seconds: -127` — a run that finished before it started, because the
  restore moved the clock back between the two readings. That is the
  checkpoint doing what it says (data *and* clock go back together), but it
  means this fermenter is not "on real time" in the way the decision above
  assumed: it is on real time until the first restore. `POST /time` with
  `checkpoint_first: false` puts it back, which is what was done; the clock
  now reads `offset_seconds: -1`. Two things to carry: a duration that spans a
  restore is not a measurement, and a guest left far enough behind will start
  failing TLS on the next fetch.

  **Fixed upstream, in ferment.** The clock now follows a restore only on a
  fermenter whose date is being driven — one where somebody has set a fake
  date (`TimeController.restores_clock`, `?restore_clock=` to decide it
  outright). The faked clock is a feature this working set has already
  declined (see the decision table), and nothing here calls `POST /time`, so
  restores leave the guest on real time and the drift above cannot
  accumulate. The clock the lab client prints after a restore is now
  conditional on what the server actually did, which is the other half of the
  `seconds: -127` report: it claimed a time the guest wasn't at.
  **This repo won't see it until `verify/flake.lock`'s ferment pin moves**,
  which waits on the change being pushed to
  [ferment](https://github.com/MatrixManAtYrService/ferment).

## The reference data: done, 775,812 documents on the shelf

**Closed 2026-11-29.** The chain works end to end, and the blob increment 4
exists for is real:

```
ref     sha256:1ada60c0845f4c175029973c089862c243fd8f9645cfa7fab3a1fefca079411b
size    46.5 MB
docs    775,812
```

| Step | What it does | Where |
|---|---|---|
| `data fetch` | upstream's 20 seed files to the drive, digests recorded | the laptop |
| `data push` | streams them into a fermenter, refusing any whose digest changed in transit | laptop → VM |
| `seed_mongo` | loads each into its collection with pymongo, dropping the collection before its first file | the VM, checkpointed |
| `export_refdata` | reads what Mongo holds, puts it on the shelf as one blob with a claim | the VM's shelf |

Loaded: 739,719 buyables across four catalogs, 15,309 reactions, 12,796
chemicals, 7,984 retro templates — 780,269 documents, of which the export
counts 775,812. The ~4,500 difference is the buyables upserting into one
another: compounds two catalogs both list collapse on their shared `_id`,
which is upstream's intent (`deploy.sh` upserts three catalogs into the first
one's collection) and not loss.

**The fault worth remembering, because it reported success.** The first
export against the seeded box (run 17) exported *nothing* and said it had
worked. `export_refdata` started from the `Deployed` handoff, so flow
restored the checkpoint `upstream_up` had taken — before the seed — and Mongo
was back to the four documents it had held in October. The inventory key
matched the claim from run 9, the shelf said "already exported", and the
report looked like a cheap no-op.

Three things in that:

- **A `Handoff` argument is a dependency, and the wrong one is silent.**
  Restoring a state is not only "bring the services up": it rolls the volume
  back, discarding whatever a later stage put there. `seeded` is now a
  `Seeded` handoff in `stages.py`, shared by both experiments, and
  `refdata_exported` starts from it. A flow that needs the data says so by
  starting from the state that has it.
- **The checkpoint tree was right the whole time.** Checkpoint 25
  (`seeded-b6c51d73...`) still held all 780,269 documents while HEAD sat at
  24. Nothing was lost; the flow asked for the wrong branch.
- **Memoisation can hide a mistake.** The shelf's claim lookup is what made
  the failure quiet: it is keyed on the inventory, the inventory was
  genuinely those four documents, and the reuse was correct. A cache that
  answers correctly about the wrong state still answers.

## Tree search: the same tree twice, with the model replaced by a table

Done as far as the port allows, 2026-11-29. `verify/experiments/tree_search_matches.py`
stands `mongo, gateway, mcts` up, runs one search, restarts the stack, runs it
again, and judges the pair. **Run 22: confirmed, all six claims**, and the
first one whose searches end on upstream's own catalogues.

| claim | what it found |
|---|---|
| `explored` | the same 6 nodes — 4 chemicals, 2 reactions — each stopped at or not, at the same price |
| `joins` | the same edges: the searches took the same steps |
| `routes` | the same 2 routes, by their reactions |
| `totals` | upstream's own counts agree: 4 chemicals, 2 reactions, 2 paths |
| `asked` | both searches asked the table the same 1 question |
| `scores` | 4 compared, worst **0.0**, inside 1e-9 |
| `priced` | 3 leaves, at prices that match the pricer asked directly: acetic acid $15.00 (Sigma-Aldrich), acetic anhydride $1.00 (LabNetwork), salicylic acid $0.23 (mcule) |

Aspirin itself is purchasable too, at $1.00, and is *not* terminal: MCTS
prices the target and searches from it anyway, which is why `priced` reads 3
and not 4.

Both arms ended with `bound=tree`: the table was explored out, not cut short
by a clock or a count.

**Buyability is an input, and there are two ways to supply it**, so there are
two cases and each recording says which it used (`terminated_by`):

| | catalogue (run 23) | list (run 27) |
|---|---|---|
| profile | `bkms` | `bkms_unpriced` |
| `custom_buyables` | empty | the table's five leaves, computed |
| nodes | 6 | **13** — 8 chemicals, 5 reactions |
| expansions | 1 | **3** |
| routes | 2 | **4** |
| scores compared | 4 | **10**, worst 0.0 |
| `priced` | 3 | 0 |

Neither is more honest than the other. The catalogue is the input a user has,
and it ends this table's search after one expansion because aspirin's
precursors are all purchasable. A list is small enough to sit inside the
recording, so two implementations can be handed it character for character,
and it chooses the depth of the tree rather than discovering it — which is why
it is the case the port's arm will be judged on. Both are on the shelf, each
keyed on the data it holds, and both recordings are committed as fixtures
(`golden/tree_fixed_expander.json`, `golden/tree_priced.json`) because they
exercise different halves of the `explored` lens: the deep one has routes and
no prices, the shallow one prices and no routes. The second recording is taken after a stack restart,
because the gateway memoizes expand-one answers in Mongo and drops that
database when it starts — without the restart the second run would be a
replay of the first and "it agreed with itself" would be a claim about the
cache.

**What is faked, and what is not.** The fake is one HTTP endpoint:
`askcos_verify.expander` serves a table of five molecules on `127.0.0.1:9399`,
and the config overlay in `nix/upstream/modules.nix` points
`tree_search_expand_one`'s `custom_prediction_url` there from `EXPAND_ONE_URL`.
No upstream file is patched — the gateway already supports the override. MCTS's
selection, its tree, its termination and its path enumeration are upstream's
own code in upstream's own environment. Two reasons to want that: a difference
between two searches driven by a neural model could be the model's, and the
real expander is the expensive half.

**Both planners are now compared.** `tree_search_retro_star` has its own
flow (`retro_star_matches`, run 58), over the same table and the same lenses,
and the second planner immediately found a fault in the harness that the
first could not: the gateway memoises expand-one answers, so `asked` was
comparing what the planner asked against what survived a cache. MCTS never
repeats a question, so it never noticed. The fix is on the comparison's side
and `totals` now claims the iteration count; `verify/README.md` has the
account.

**The port's arm landed, and the claims were already written.** Upstream
against itself came first on purpose: a search that does not agree with itself
cannot be compared to anything, and learning that would have meant
redesigning the comparison rather than debugging a port. It agreed, so when
`modules/mcts` arrived it plugged into six claims nobody had to invent for
the occasion — and confirmed all six, twice.

Worth recording about the shape of that arm: it needs **no recorder inside
upstream's process**, unlike the expansion comparison below it, because
everything the search's callees told it is in the answer upstream gives back.
The table kept its own answers, `purchase_price` and the history counts are
node attributes that survive upstream's serialisation, and canonicalisation is
derived and then *checked* against upstream's own tree. One fewer conda
environment, and one fewer place where two implementations could be handed
different inputs.

**The termination problem, and how it was solved.** Upstream's search is
bounded by wall clock: `while elapsed < expansion_time and not done`. Two runs
the clock interrupted that happen to agree are luck reported as evidence, so
every recording says which bound stopped it and `compare.judge_trees` reports
`undecided` rather than comparing one the clock ended.

**Termination comes from the catalogue.** Until increment 4 landed it came
from `custom_buyables` in the request: the pricer looks in Mongo, Mongo was
empty, so the instrument had to say where to stop. Run 20 was the first search
with that list empty and all 739,719 purchasable compounds seeded, and the
tree it built is the one above — one expansion, because aspirin's precursors
really are things you buy. That is not a weaker search, it is the honest one.
The price each leaf stopped at is in the recording and in the `explored` lens,
so a port whose catalogue answers differently is caught by the shape of its
tree rather than by a number at the end.

Seven faults, found in this order, each by something cheaper than the last:

- **ruff and `ty` caught two in seconds**, as in increment 3. Then run 12
  failed on an error my own tree had already fixed: `experiment run` posts
  only the script, and the library is whatever `fermenter deploy` last
  pushed. A library change needs a deploy first.
- **the gateway checks the one-step model's name before it forwards.** MCTS's
  default is `reaxys`; this working set serves `bkms_metabolic` only. The
  request was rejected with a 422 — and MCTS tried to parse that as a
  response, swallowed the `ValidationError`, and reported a tree with one
  node and no reactions. **An empty tree, not an error.** The stage's own
  check — the expander was asked nothing, so this recording is not evidence —
  is what names it. That check was written before the fault appeared, which
  is the argument for writing it.
- **the envelope has two spellings.** The module answers
  `{"status", "error", "results"}` and the gateway wraps it as
  `{"status_code", "message", "result"}`. Reading the wrong one turned a good
  tree into "no tree in the answer".
- **the first bound check guessed and guessed wrong.** It inferred the bound
  from whether every chemical had been expanded; the table runs out before
  the depth limit does, so a search that finished in half a second was called
  one the clock cut short, and run 14 reported `undecided` on six claims that
  were all true. Upstream reports how long `build_tree` took, so the question
  answers itself. Run 15 is the same searches, measured instead of guessed.
- **two of the three fields the `explored` lens compared were constants.**
  Run 20 reported `target_done=False` for both arms of a search that had
  explored its whole table, which read like a finding and was not. Upstream's
  `get_graph_from_tree` copies the tree, collapses it, and then deletes every
  node attribute outside its `PATH_KEY_DICT` (mcts `utils.py:184`);
  `expanded` and `done` are not in that dict, so they never leave the module.
  Both had read `False` on every node of every run, run 14's golden fixture
  included — agreeing for free, inside a claim that said "the same decision
  about each". What the answer *does* carry is `ppg`, and with Mongo seeded
  that is the stopping decision itself, so the lens now compares
  `(terminal, ppg)` and `target_done` became `priced`: how many leaves the
  pricer put a price on. A search that terminates with nothing priced
  terminated on the instrument.
- **and then read the price under the wrong name.** Run 21 confirmed all six
  claims and reported `priced=0` for both arms — with 739,719 purchasable
  compounds in Mongo and three of the search's four chemicals bought from real
  catalogues. MCTS stores the pricer's answer as `purchase_price`
  (`mcts_controller.py:271`); `ppg` is a copy `full_update` makes later, while
  paths are enumerated, and is not in the tree the module answers with. Both
  names are in `PATH_KEY_DICT`, so both survive and both are read now, the one
  that is really there first. Zero is not a price either: upstream stores
  `0.0` for a chemical the pricer did not find and reads it back as not
  buyable, so `priced` counts prices above zero. Two runs to get one field
  right, and the thing that caught it both times was a number that had no
  business being constant.
- **the stack's checkpoint was keyed on this repository's commit**, so every
  commit — a docstring, a test, a lens — renamed the stage, which renamed
  `seeded` downstream of it, which re-seeded 780,269 documents. Runs 20 and
  21 each paid about twenty minutes for changes that cannot touch what
  upstream runs. It is keyed on `stack.stack_key` now: the launchers'
  derivation paths, from one `nix eval` and no build. A derivation path is the
  hash of everything that goes into the launcher, so it moves when a pin, a
  conda spec or the gateway's generated config moves, and sits still for
  everything else — checked by hand both ways, and then measured: run 22 paid
  the last re-seed for the rename (**13m 46s**), and run 23, a
  documentation-only commit, restored both checkpoints instead
  (`reused=32`, `reused=33`, no load at all) and finished the same six
  confirmations in **2m 41s**.

Reading upstream for all this also turned up two Mongo databases the gateway
writes *while it runs*: `cache` (its memo of module answers) and `results`
(saved searches). Either would have been exported by increment 4 as reference
data and made every export key differently — the same fault `logs` had, found
by reading rather than by a failed run. Both are skipped now, with a test.

## The machines

| Machine | What it is | Reach it |
|---|---|---|
| matrixtwin (this one, 192.168.90.110) | the workstation; agents run here. Little free disk | you're on it |
| **the amd64 box (192.168.90.13, `choedankal`)** | Debian 13, x86_64, 32 CPUs, 125 GiB RAM, KVM. Lima runs fermenter VMs under qemu as the `ferment` user. Checked 2026-11-28: 478 GiB free on `/`, host-side pieces already at ferment's current pins (Lima 2.1.3, QEMU 10.2.4, the `nixos-lima-v0.2.2-x86_64` image), so `ferment bootstrap` has nothing to do. **Memory is what's full**, not disk: 114 of 125 GiB are in the two running fermenters | `ssh ferment@192.168.90.13`, which works from here with `~/.ssh/id_ed25519` |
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
  `[hosts.skillet-b]`** in the billing agent's `~/.config/ferment/config.toml`.
  It creates fermenters from them. As it turns out this is moot from here: that
  config belongs to the `matt.rixman` account on this workstation, and the
  `matt` account (where these agents run) has no ferment config at all, so the
  one written for this work is its own file and nothing in it can disturb
  theirs. What *is* shared is the remote `ferment` account's Lima homes, which
  is why this work gets a `lima_home` of its own.
- Restoring other checkpoints, applying other stacks, or stopping and
  starting the VMs don't harm what's kept: the billing experiments restore
  their own entry and apply their own stack first.

## Getting a fermenter for this work

**The host is full.** skillet (72 GiB) and skillet-b (52 GiB) together hold
~114 of its 125 GiB, so a third fermenter won't fit while both run. Of the two
ways to get capacity, the first is recommended:

**Done, 2026-11-28**: skillet is parked and a fermenter host entry
(`amd64-askcos`) is in `~/.config/ferment/config.toml` on the `matt` account,
with `lima_home = /home/ferment/lima-askcos` and 16 CPUs / 48 GiB / 300 GiB.
`cache_root` is on the internal NVMe (`~/.local/share/ferment/cache-askcos`),
and stays there: a cache is a Lima host directory, the Lima host is the box,
and the drive is attached to the laptop (see "The drive" below). The cache is
a nix mirror and other things nix can make again, so losing it with the box
costs a download and nothing else. Stopping `skillet-workload` took a forced kill after QEMU ignored the
power button for three minutes — expected with a 64 GiB guest, and its disks and
checkpoints are intact, but worth knowing before restarting it.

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
   cache_root = "~/.local/share/ferment/cache-askcos" # nix mirror etc: the box's own NVMe
   cpus = 20          # one VM: real clock, no split (see the decisions above)
   memory_gib = 56
   disk_gib = 300
   vm_type = "qemu"
   image = "/home/ferment/.local/share/ferment/images/nixos-lima-v0.2.2-x86_64.qcow2"
   qemu = "/home/ferment/.local/share/ferment/qemu-wrap/bin/qemu-system-x86_64"
   outbound = ["cache.nixos.org", "tarballs.nixos.org", "channels.nixos.org", "releases.nixos.org",
               "github.com", "api.github.com", "codeload.github.com", "objects.githubusercontent.com",
               "raw.githubusercontent.com", "gitlab.com", "conda.anaconda.org", "repo.anaconda.com",
               "fastdl.mongodb.org", "download.pytorch.org", "huggingface.co", "cdn-lfs.huggingface.co",
               "pypi.org", "files.pythonhosted.org", "www.dropbox.com", "dl.dropboxusercontent.com",
               "uc*.dl.dropboxusercontent.com", "registry.npmjs.org",
               "extensions.duckdb.org"]

   [hosts.amd64-askcos.cache_locations]
   shelf = "/srv/ferment-askcos/shelf"
   ```

   The sizes are suggestions within what parking skillet frees. Grow the
   `outbound` list by watching what gets refused: an attach prints every host
   it turned away as it closes, and a build that fails with `curl: (22) ...
   403` was refused rather than broken. `tarballs.nixos.org` and
   `fastdl.mongodb.org` (mongodb-ce's own download) were found exactly that
   way; conda, PyPI, PyTorch and Hugging Face are in the list above for the
   module environments, but expect to add more as each module is first
   started. `extensions.duckdb.org` was the latest: at duckdb-wasm 1.32.0
   Parquet is an autoloaded extension rather than part of the engine, so
   `nix/duckdb` pins the extension too and the VM has to be able to fetch it
   once. Until it is on the list, the pricer's `port` arm fails with a fetch
   error -- which is the right failure, since nothing should claim the port
   agrees with upstream on a run where the port never built.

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

   **Decided**: the thin consumer, under `verify/` (above). The parts of
   ferment it needs are all library calls — `ferment.vm` for create and
   delete, `ferment.ssh` for the push, `create_app` + `experiments_router` +
   `proxy_router` for the server, `ferment.attachments` and `ferment.hub` for
   the attach.
2. **Checkpoints cover only the volume's `dirs`.** The volume is built for
   MySQL's data dir but snapshots any directories configured as its `dirs`, in
   one instant (`ferment/volume.py`). Mongo's `dbpath` **and**
   `$ASKCOS_AMNESIC_STATE` go there, or a checkpoint holds neither the
   reference data nor the conda environments.
3. ~~**Caches mount into the control VM only, never the workload VM.**~~ Moot
   on a one-VM fermenter, which is what the clock decision buys: the caches
   mount where the environments are resolved and where they run. It comes back
   if anything ever needs `--split`.
4. **Long steps need the control VM's Airflow, which ferment doesn't
   install** (`docs/wiki/your-project.md`). Mostly avoidable here: an
   experiment already runs in a systemd unit that survives the client
   detaching, so resolving the conda environments or seeding Mongo can be an
   ordinary (slow) stage inside one. Reach for Airflow only if something wants
   retries and a UI per step.
5. **The reference trail is reusable only while its fermenter (or a shared
   shelf) is reachable.** The hub pins blobs but not claims yet
   (`docs/wiki/across-fermenters.md`).
6. **Two things that bit on the first run** (2026-11-28), both worth knowing
   before writing a consumer: the key a `VMSpec` authorizes must be
   `ferment.identity.client_key()`, because that is the identity every
   `ssh_target` offers — authorizing a personal `~/.ssh` key gives a VM that
   refuses the client that made it. And every byte the VM downloads goes
   through the attached client's proxy, so a first build is bounded by the
   laptop's link to the box, not by the box: that is what the drive's `nix`
   cache is for, and why the bootstrap copies its closure there.
7. **`ferment.procompose.Process` has no restart cap.** Its `restart`
   defaults to `on_failure` and renders no `max_restarts`, so a process that
   cannot start at all is restarted forever: the gateway span **1971 times in
   an hour** on the first `stack up`, and the restarts buried the first error
   under identical copies of itself. The consumer therefore sets
   `restart="no"` for everything but mongo (`verify/askcos_verify/stack.py`) —
   a module that exits is a verdict, and only mongo has a transient failure
   worth retrying (a port its previous run hasn't released). Upstream's own
   `process-compose.yaml` caps at 3 and 5; ferment's `Process` should carry
   `max_restarts` too, which is a small change to ferment when the user wants
   it.
8. **Deriving the push root from `__file__` sends the Nix store.** The second
   push failed with a bare `tar ... exit status 2` and a 1.9 GB log: installed
   by Nix, `askcos_verify` lives in the store, so `Path(__file__).parents[2]`
   was `/nix/store`, and `ssh.push_dir` set about tarring all of it — 2.7 GB
   of it reached the guest before the extraction broke. A pushed root has to
   be found from the working directory (or named in `ASKCOS_AMNESIC_REPO`) and
   confirmed by markers in the tree, which is what `cli._repo_root` now does,
   with a test. Anything else that learns its own location this way has the
   same bug waiting in it.
9. **An FHS root hides the host's `/etc`, and with it the proxy's CA.** Every
   `*_CA_BUNDLE` and `SSL_CERT_FILE` on a fermenter names
   `/etc/ferment/outbound-ca.pem`, which the outbound proxy signs with. Inside
   `buildFHSEnv` that path is gone, and the failure is lopsided: conda
   resolves and links an entire environment (it trusts its own bundle) and
   then pip dies with "Could not find a suitable TLS CA certificate bundle".
   The root binds it back with
   `extraBwrapArgs = [ "--ro-bind-try /etc/ferment /etc/ferment" ]` — `-try`,
   so a machine without a proxy still builds.
10. **`0.0.0.0` is loopback to the kernel and a proxied host to `requests`.**
    Upstream's `module_config` addresses its own services as
    `http://0.0.0.0:<port>/predictions`. A fermenter exports `HTTP_PROXY` and
    a `NO_PROXY` that lists `localhost,127.0.0.1,::1` — not `0.0.0.0` — so the
    gateway's hop to a module leaves the machine, the allowlisting proxy
    refuses it, and the only symptom upstream reports is `response.json()`
    raising on the refusal page. It reads exactly like a broken module, and
    the module is fine. `verify/askcos_verify/stack.py` adds `0.0.0.0` to
    `NO_PROXY` for every process, with a test.
11. **An open port is not readiness, and the stack now says so per module.**
    torchserve binds 9410 before forking the worker that loads the model, so
    a TCP probe passed while the worker crash-looped, the board showed Ready,
    and the first real request returned a 500. A spec in
    `nix/upstream/modules.nix` can now carry `readyExec` — for
    `template_relevance`, the management API agreeing that every model has a
    worker in `READY` — and it is published in `#upstream-specs`, so the
    local process-compose stack and the fermenter use the same one. The same
    spec can carry `stopCmd`: torchserve's JVM outlives its launcher even with
    `--foreground`, so `stack down` used to return with the port still held
    and the next launch refusing, which showed up as a module that "completed"
    while the previous instance quietly served.
12. **A destructive hook in a shared code path.** `preStart` prepares a
    module's work tree and is shared by the service launcher and by
    `upstream-python-<module>`, which asks that module's own RDKit a question
    *while the service is running*. Putting torchserve's "stop a stale
    instance" there meant the recorder killed the service it was about to
    query, and the only symptom was `Connection refused` from the recording
    script. Destructive hooks are `preLaunch` now, which only the service
    runs. My own fault, an hour after writing the hook.
13. **Architecture isn't checked per arm.** Have the reference stack's
   `deploy()` refuse a non-x86_64 fermenter with
   `ferment.lab.outcome.NeedsChange` (`docs/wiki/needs-and-requirements.md`).

## The drive, and why fermenters are disposable

**Corrected 2026-11-29.** An earlier draft of this document said the 1 TB USB
drive would be attached to the amd64 box, and planned ext4, an fstab entry and
a ferment cache on it. That was wrong in the way that matters: it made a
fermenter's disk somewhere data lived, so deleting a VM would have lost work.

The drive attaches to **the laptop**, at `/Volumes/Extreme`. The rule that
follows:

> A fermenter is working memory. Code comes from this repo, software from nix,
> weights from `nix/weights`, and everything else that has to survive a
> session lives on the drive. Deleting a fermenter and making another one
> should cost minutes of copying, never another download.

`askcos_verify/datasets.py` is that store — the *stash*. It is deliberately
not a ferment shelf: a shelf is a Lima host directory mounted into the VM, and
the host that runs these VMs is the amd64 box, not the machine holding the
disk. What it borrows from ferment's shelf, and from
`skills-ebb-ferment/docs/sync-data.md`, is the shape: keys, the data, and a
little JSON beside each saying where it came from.

```
nix run ./verify# -- data ls                  # what upstream publishes, and what we hold
nix run ./verify# -- data fetch --profile all # download once, to the drive
nix run ./verify# -- data ls --verify         # re-read every file and check its sha256
```

`$ASKCOS_STASH` names another place. With the drive detached, every command
says so instead of quietly creating an empty stash under a dead mount point
and re-downloading 776 MB.

### What is on it, and what that costs

Upstream's `scripts/download_data.sh` fetches twenty files from Dropbox,
**776 MB in total** — small, because the weights are not among them. The
manifest records each file's size, the Mongo collection it seeds and whether
`deploy.sh` inserts or upserts it, because how a file is loaded is part of
what it is: the four buyables files are upserted into one collection in a
fixed order, and loading them differently gives a different database.

| Profile | Files | Size | What for |
|---|---|---|---|
| `bkms` (default) | 7 | 47 MB | what this repo's comparison needs: the free enzymatic set, plus the buyables |
| `open` | 11 | 241 MB | everything redistributable |
| `all` | 20 | 776 MB | the lot, as upstream's own script fetches it |

The buyables are in the default profile for a reason found by increment 5:
with an empty Mongo nothing is purchasable, so a tree search has to be *told*
what to stop at (`custom_buyables` in the request). That is a property of the
instrument, not of upstream. Seeded buyables let a search terminate the way a
user's would — and as of run 20 they do: `custom_buyables` is empty, and all
739,719 purchasable compounds are in Mongo. Aspirin and every precursor in the
fake expander's table turn out to be in them, at prices from four vendors,
which is why that search ends one expansion in.

### Licence tiers are recorded, and nothing is gated yet

Downloading upstream's own files to run upstream locally is not
redistribution, so no command here refuses anything. The tiers are recorded
because the thing that will act on them is coming: an enabled-datasets switch
in the amnesic UI, with one set on by default, one behind accepting terms, and
one greyed out beside a link explaining how to bring your own.

| Tier | Files | Size | Terms |
|---|---|---|---|
| `open` | 11 | 241 MB | MIT or "free use" per upstream's papers |
| `noncommercial` | 2 | 37 MB | CC BY-NC 4.0: the Reaxys sets, and upstream's *default* model |
| `vendor` | 4 | 44 MB | catalogs upstream got from vendors; terms never published, so local use only |
| `unverified` | 3 | 454 MB | published, but what it contains or inherits is not established |
| `byo` | 0 | — | never hosted: the person supplies it. The CAS sets are this, and `fetch` says so rather than pretending |

One thing the manifest settles, which the research round-up had left open:
**the public download does include Pistachio and Reaxys records**, not only
abstracted templates — `historian/reactions.pistachio.json.gz` (36 MB),
`historian/historian.pistachio.json.gz` (12 MB) and
`templates/retro.templates.reaxys.json.gz` (36 MB) are all fetched by
upstream's own script with no credentials. That is why they are `unverified`
and `noncommercial` here rather than `open`: upstream publishes them, and what
may be done with them downstream is a separate question from whether they can
be downloaded.

### The drive's filesystem

exFAT, which is case-insensitive and does not persist permissions. Nothing
stored there needs either: the keys are upstream's own lowercase paths, the
contents are gzip and JSON, and a nix binary cache would be plain files too.
It would need reformatting for a nix *store* or git mirrors, which want
symlinks and case sensitivity. Until then exFAT has the advantage that the
Linux box can read the drive too.

### Seeding a fermenter from it

Built and used. `data push` streams a file from the stash into the fermenter,
and the `seeded` stage loads it with pymongo — the VM has no `mongoimport`,
and adding mongodb-tools to the closure for a job pymongo can do would be a
worse trade. The stage is keyed on the manifest entries it loaded, by name and
digest, so a restored checkpoint says which data it holds, and a run with
different data is a different stage rather than an addition to somebody
else's collection.

**What a re-seed costs, and when you pay it.** About twenty minutes for the
`bkms` profile's 780,269 documents. You pay it when the *stack* the seed was
made on changes, because `seeded` starts from `upstream_up`'s handoff and a
stage's fingerprint includes the stage it starts from. That used to mean every
commit to this repository, which is how runs 20 and 21 each came to re-seed
for a change to a lens; `upstream_up` is keyed on the launchers' derivation
paths now, so the bill arrives only when what upstream runs really changes:
run 22 took 13m 46s building and seeding, and run 23 — a commit that touched
only documentation — restored both checkpoints and ran the same comparison in
2m 41s. A genuinely new module set still pays it once.

## Decisions, with recommendations

Taken on 2026-11-28, for the design above. Each says what it costs to reverse.

| Decision | Taken | Why, and the way back |
|---|---|---|
| The clock | real time, one VM | Nothing here reads the date, and a wall-clock-bounded search isn't fixed by moving the clock. `fermenter create --split` is the way back, and it only matters if something needs a faked date |
| The fermenter layer | **a thin consumer in this repo**, borrowing the worked consumer's shapes | ferment is a public library someone else is actively using; lifting a generic create/deploy/attach into it is right only once two consumers show the same seam, and this one is a few hundred lines. If the seam does show, lift it then — the consumer is where the duplication will be visible |
| The module environments | **conda at first run, in a checkpointed stage, inside an FHS root** | Nix-ifying six conda environments is days of work whose only payoff is a split fermenter, which the clock decision already says isn't wanted. One VM means the caches mount where the environments run, and the checkpoint makes the cost one-time per pin. The catch, found on the first run: a fermenter's guest is **NixOS**, which cannot run conda's generic dynamically linked binaries at all — its `/lib64/ld-linux-x86-64.so.2` is a stub that only explains why. `nix/upstream/default.nix` now runs each launcher inside `buildFHSEnv` on Linux, which covers both the pip steps (they run the environment's own python) and the service. On a Mac nothing changed |
| Where ferment comes from | `github:MatrixManAtYrService/ferment`, pinned in `verify/flake.lock` | Keeps the top-level flake, and everyone who only wants askcos in a tab, from ever evaluating it |

Still the user's to say:

- **Park skillet?** A third fermenter doesn't fit while both of theirs run:
  114 of the box's 125 GiB are in skillet (72) and skillet-b (52). Stopping
  skillet's two VMs keeps their disks and so their checkpoints, and it has no
  delete-me date. It's needed from increment 1b, which is the first step that
  actually starts upstream's modules; 1a and 2 can be built elsewhere first.
- **Which host for the candidate arms meanwhile**: matrixtoaster (the Mac
  mini, a Lima host already) or this workstation, which has little free disk.
