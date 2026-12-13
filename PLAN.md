# askcos2_amnesic: plan

ASKCOS in a browser tab. The host serves static files; all compute, data
lookups and state live in the visitor's tab and are forgotten when it closes.

Status: phases 0 and 1 built; phase 2 built except the x86 golden
derivations, which are deferred by choice; phase 2b, RDKit at upstream's pin
under Emscripten, built and settled; phase 2c, the candidate running in a
tab, measured. Written 2026-11-27, revised the
same day after a prior-art review (see "Sources of the facts below"), and
again as each phase was built and measured. See README.md for how to run what
exists.

**Redirected 2026-12-07.** The audience changed: more people have turned up
who want ASKCOS without a 32 GB machine and without MIT's servers, and the
conference presenter is now the lesser case. The goals below are reordered
for that, the design it led to is in "A link that builds a local world", and
the order of work is in "The order from 2026-12-07" under Phases. Everything
dated before then stands as the record of what was built and why.

## Goals

In order. The first three were reordered or added on 2026-12-07.

- **A newcomer follows one link and is using ASKCOS**, with nothing
  installed, on an ordinary laptop, with no server-side compute.
- **What they get matches a guest session at askcos.mit.edu by default**, as
  closely as it can be made to, so that a difference they notice is a known
  and listed one. Deviations are then decided with the people who run
  upstream, not assumed in advance.
- **The data outlives any one host.** A file is named by its hash, any
  number of hosts can serve it, a user can keep a copy on disk that is
  itself a mirror, and once it has loaded the page works with the network
  unplugged.
- One hosted page serves every audience. The page a bare visit reaches
  starts from freely usable data; a link can ask for more, including
  upstream's non-commercial default model, and the visitor sees and approves
  what it asks for before anything is fetched. Restricted data is brought by
  whoever is entitled to it. We never host bytes we may not host.
- Upstream ASKCOS stays a pinned dependency, and every rewrite is checked
  against the upstream service it replaces.
- A presenter can host it on one machine over a LAN with no internet, and a
  rehearsed demo replays instantly from cache. Built and measured
  (`docs/equivalence/lan.md`); no longer what orders the work.

## Non-goals

- Multi-user accounts, sharing, or server-side persistence.
- Jobs that survive the tab closing.
- Safari as a first-class target (see Browser targets).
- **Model retraining**, and this one decides a lot. Weights, the template
  sets that go with them, and a buyables catalog are all that a planner
  needs; the raw reaction corpora (Pistachio, Reaxys, CAS source data) exist
  to train models and to show literature precedents, so none of them is
  load-bearing. That removes the largest files and most of the licensing
  problem at once.
- CAS-trained models and data, which are not obtainable: in upstream's own
  `scripts/download_data.sh`, 20 files come down by plain unauthenticated
  `wget` and exactly two — `reactions.cas.min.json.gz` and
  `retro.templates.cas.json.gz` — are wrapped in a check for
  `DROPBOX_LINK_PASSWORD` and sent with a `DROPBOX_ACCESS_TOKEN`. That is the
  MLPDS membership gate, and there is no route through it.

**Full parity is the destination, not a non-goal.** Everything upstream does
should eventually run in the tab. What follows is an order of work, and the
amnesic view shows the unported parts as greyed-out checkboxes so a user can
see what this build cannot do yet rather than guessing.

## Architecture

```
static host ──► browser tab (one origin, HTTPS, cross-origin isolated)
                 ├─ view switcher: the askcos view, or the amnesic view (below)
                 ├─ UI: upstream Vue frontend, built from source with one patch
                 ├─ API adapter: answers the frontend's /api/* calls in-page
                 ├─ job runner: web workers, cancel, progress, concurrency cap
                 ├─ cache: whole-job layer + leaf-call layer, persistent, exportable
                 ├─ resolver: one async interface per module
                 │    ├─ local: Rust → WASM module (instantiated on first miss)
                 │    └─ remote: HTTP to an upstream service (for unported modules)
                 ├─ chem module: RDKit + rdchiral_cpp, C++ → WASM via Emscripten
                 ├─ inference: ONNX Runtime Web (WASM + SIMD baseline, WebGPU if present)
                 ├─ reference data: DuckDB-WASM over static Parquet; hot sets in memory
                 ├─ session state: in-memory, tab lifetime, export/import as a file
                 ├─ dataset registry: which sets are enabled, and on what terms
                 ├─ debug recorder: module-to-module messages, off by default
                 └─ telemetry view: cache hits, live runs, module loads, queue
```

Decisions:

| Area | Decision |
|---|---|
| Compute | Rust rewrites of upstream module logic, compiled to WASM. Chemistry is reached through a callback, so each module's logic is testable natively |
| Module packaging | Plain `wasm-bindgen` modules orchestrated from JS. Interfaces are still written down as typed contracts so a move to WASM components stays possible |
| Chemistry | One Emscripten module containing RDKit's reaction code and `rdchiral_cpp` (MIT C++), compiled rather than rewritten. Rust modules call it through JS glue |
| Models | Weights converted to ONNX at build time from upstream model files, never hand-ported; run with ONNX Runtime Web |
| Reference data | Mongo's seeded collections become Parquet, queried with DuckDB-WASM; buyables held fully in memory; every lookup batched |
| Runtime data | Users, banned lists, saved results, job metadata held in memory per tab |
| Queueing | Celery, RabbitMQ and Redis are replaced by an in-page job runner that speaks the frontend's submit-then-poll protocol |
| Caching | Two layers; hits must not load a model; cache lives in OPFS, survives the tab, and can be exported and served as a static file |
| Frontend | Upstream `askcos-vue-nginx` (public, MIT) as a flake input, built from source |
| Unported modules | Reached through the same interface as a remote call |
| Upstream tracking | Upstream repos are flake inputs; equivalence is a flake check |
| Licensing | Each model and data file carries a provenance tag; the default bundle contains only freely usable ones |
| Dev orchestration | Native processes under process-compose (pattern from `~/src/cloverpatch`), no containers |

## The two views: askcos, and amnesic

The page shows one of two views at a time, switched by a thin bar at the top.

- **The askcos view** is upstream's own frontend, as close to an exact clone
  as the one-line API patch allows. Nothing this project adds appears in it,
  with one exception, decided 2026-12-06: the footer. As shipped it claimed
  FastAPI, MIT's privacy statement and an unrelated commit, so it now names
  what is actually running instead (see
  [docs/equivalence/frontend.md](docs/equivalence/frontend.md)). The
  exception is for correcting false statements, and is not a precedent for
  adding features to this view.
- **The amnesic view** is this project's control surface: session files, the
  cache, debug recording, and which datasets are enabled.

**Why one page with two views, and not two browser tabs.** The interesting
state is per-document, not per-origin: the instantiated WASM modules, the
loaded ONNX sessions, the job runner's workers and queue, and the in-memory
hot sets all belong to the document that made them. A second browser tab is a
second document with its own cold copy of all of it, so a "manage state" tab
opened beside the app could not show what the app has loaded, could not clear
it, and could not export a session without first loading gigabytes of its own.
Cross-origin isolation and `SharedArrayBuffer` are per-document too. So the
switcher is in the page, and both views talk to the same runtime objects.

**Why a top bar rather than a side bar.** Upstream's frontend owns its left
navigation, and the askcos view has to keep looking like upstream — a side bar
would compete with it, and every pixel of disagreement is a pixel a user has
to discount when comparing this to the real thing. A top bar is also the
honest place for it: it is chrome *around* the clone, not a feature *of* it.
Reversible if it proves wrong.

**Why the name is the design.** The page is amnesic: by default it finishes a
session holding nothing. Everything below is a way of choosing what to
remember, and the amnesic view is where that choice is made.

### Four kinds of state, with different lifetimes

| State | What it is | Lives | Exported as |
|---|---|---|---|
| **Datasets** | the reference data a search can draw on: templates, buyables, the historian | OPFS, content-addressed, survives the tab | not exported; re-fetched by key from the host |
| **Cache** | finished job results and leaf-call results, so a rehearsed demo replays without loading a model | OPFS, survives the tab | a cache file, which can also be served as a static asset beside the bundle |
| **Session** | the current UI state: the tree being explored, settings, banned lists, what has been run | memory, tab lifetime | a session file |
| **Debug recording** | every module-to-module message, for offline analysis | memory while recording, off by default | a recording file |

Each has a control in the amnesic view: save or load a session, save or load a
cache, clear all or part of the cached results, start or stop recording, and
enable or disable a dataset.

**A fifth panel shows what this build can and cannot do.** Upstream has 35
modules; the near-term target is the 15 of `retro_minimal`. The rest appear
as greyed-out checkboxes, named, with a word on why — "needs beam search",
"needs the reaction corpus", "not ported yet". That is the same mechanism as
the restricted dataset tier and the same reason: somebody comparing this to
upstream, or to a published figure, should be able to see the gap rather than
infer it from a worse answer. A checkbox goes live when its module's
comparison passes, so the panel is a readout of the verification flow rather
than a hand-maintained list.

**Clearing is per-part, not all-or-nothing.** "Clear the cache" is the wrong
granularity for the thing people actually hit: one module's answers look wrong
after an upstream bump, and the rest of a rehearsed demo should survive
dropping them. So the cache is clearable by module, by job, and entirely.

**Debug recording is the verification flow's own instrument.** What it records
is what `verify/askcos_verify/lenses.py` already compares: the question each
module was asked and the answer it gave. A recording from a user's tab is
therefore replayable through the same comparison that gates an upstream bump,
which is the difference between "it looked wrong" and a refutable claim. Off
by default because it holds everything the user typed.

### Datasets: three states, and how a hosted page reaches each

**Revised 2026-12-07**: the three states stand, but the way into the second
is no longer only a checkbox in this view. A link can ask for a set, and the
init screen is where its terms are shown and accepted ("A link that builds a
local world", below). `pistachio` also starts off, not on: its licence is
recorded as "free use (reported)" and unconfirmed, and a bare visit should
fetch nothing whose terms we have not read.

The licence tiers in "Licensing and provenance" are not a build-time choice.
They are a switch in the amnesic view, because the same hosted page serves
people under different terms:

| In the UI | Which data | What the user does |
|---|---|---|
| **On, by default** | the `open` tier: MIT and "free use" sets | nothing; it is what the page ships with |
| **Off, with a checkbox** | the `noncommercial` tier: the Reaxys sets, which are upstream's *default* model | reads the terms, accepts them, and the page fetches the set from the host it was served from |
| **Greyed out, with a link** | the restricted tier: the CAS sets, and anything whose terms forbid us hosting it | follows the link, which explains how to self-host this page with that data alongside |

So one deployment covers all three audiences: a commercial user gets the open
tier and nothing else happens; a non-commercial user ticks a box and gets
upstream's default model; someone entitled to restricted data hosts the page
themselves and brings the data with them. Nobody has to build a different
bundle, and we never ship bytes we may not ship.

**The third state must be visibly different from the second.** A greyed
checkbox with a link says "this exists, and here is why you cannot have it
from us" — which is the truth. Hiding it would leave a user comparing route
coverage against a published paper with no way to know what is missing.

**This has a counterpart in the verification flow already.**
`verify/askcos_verify/datasets.py` carries the same tiers as data, for the
same reason: the thing that acts on them is this switch
(`open`, `noncommercial`, `vendor`, `unverified`, and `byo` for what nobody
hosts for us). A dataset that the fermenter can seed and the page cannot
enable would be a comparison of two different systems.

## A link that builds a local world

Decided 2026-12-07. One mechanism covers licence gating, data that moves or
is replaced, mirrors, an offline copy, and later peer-to-peer transport.

### The pieces

- **A dataset is named by its hash.** A *manifest* lists every file the page
  can use: upstream's name for it, its sha256, its size, its licence tier,
  what it was derived from, and a list of *sources* it can be fetched from.
  The hash is the identity and a source is a hint. A host that serves other
  bytes under the same name fails the check and is reported by name; a
  second host carrying the same bytes shares the load. This is what `nix`
  already does for the weights and what `datasets.py` does for the seed
  files; the manifest carries it into the tab.
- **A large file is a list of chunks.** Pieces of 64 MB or so, each named by
  its own hash; the file's identity is the hash of that list. That keeps
  every piece under what a git host accepts for one file, makes an 866 MB
  download resumable and checkable as it arrives, and never asks a tab to
  hash a gigabyte held in memory. It is also the shape BitTorrent has, so a
  peer-to-peer source later is one more kind of source and not a redesign.
- **The app and the data are separate things to host.** The app is a small
  static site that any Pages service takes from a push: no vendor's
  large-file feature, nothing GitHub has that GitLab lacks. The data is a
  directory of hash-named chunks and a manifest, on any static host that
  answers cross-origin requests.
- **A profile is the back end's configuration.** Which template sets and
  data files are enabled, which modules, the planner's starting settings,
  and which manifest. Its vocabulary is upstream's: the file names of
  `scripts/download_data.sh` and the module names of
  `configs/module_config_full.py`, so that somebody who has deployed ASKCOS
  recognises their own choices as checkboxes.
- **A link carries a profile and nothing else.** In the URL's fragment, so
  that it reaches no host's log. Data that is not the default's is given by
  reference: a manifest's address and its hash, never the manifest, so a
  link stays short however much it points at. A link may name data and
  never code.
- **A session file carries its profile too.** Configuration travels by link;
  what a user made travels by file, because it does not fit in a URL. The
  file holds both, so loading one on another machine can offer to build the
  world it was made in. Two ways to set a configuration is fine.

### What a visitor meets

1. **The init screen, before anything is fetched.** Everything the link
   encodes, as checkboxes that can be changed: sets, files, modules,
   settings. Beside each set its size, its measured memory in a tab, its
   terms and attribution, and the hosts it would come from. A bare visit
   meets the same screen with the open tier chosen. Somebody who clicked a
   link as if it were a place has cost the hosts one small page.
2. **Approval accepts the terms of what is ticked.** Decided 2026-12-07:
   upstream serves `reaxys` to any guest by default, so a link may ask for
   it, and unticking is how a visitor whose use is commercial declines.
3. **Progress they can read**: per file, how much, from which host, checked
   or not, so that it is plain a whole local world is being assembled.
4. **Run**, which switches to the askcos view in a way that shows the way
   back. The amnesic view holds the same controls afterwards, with two
   buttons: apply to this session, or copy a link that starts a new one.

### Kept, offline, and passed on

- **What is fetched is kept in the browser's origin storage, by hash.** A
  reload or a second click on the same link fetches nothing. This is a
  change from the 2026-12-02 review's "OPFS is not in the first build": that
  was about state a user made, which must not depend on a store a browser
  may evict. Data named by hash can always be fetched again, so eviction
  costs a download and nothing else.
- **Whole files, never remote ranges.** Once the progress bars finish the
  page asks no host for anything, so a user can unplug before typing a
  molecule and know that no host can reconstruct what they looked up from
  the ranges of a Parquet file they read. That is a claim an experiment can
  refute: count requests after Run.
- **Save to a folder, load from a folder.** The saved folder has the layout
  a host serves, so a copy on a disk, a copy served from `localhost` and a
  public mirror are one format, and everyone who keeps one is another copy
  of the data. Loading from a folder needs no server. `localhost` works as a
  source like any other, but a public page asking it is something Chrome
  now puts a permission prompt in front of, so it is not the first thing to
  ask of a newcomer.

### Hosting

- First: the app on GitHub Pages, the data in an object store paid for by
  the project. Measured 2026-12-07: the site as built is 1.2 GB with one
  file of 866 MB, against Pages' limit of about 1 GB a site and git's
  100 MB a file. Without `pistachio` it is about 300 MB.
- The page is single-threaded by choice (`web/runtime/assemble.mjs`), so it
  should not need the isolation headers a Pages host cannot send. The LAN
  build sends them; that the page works without is to be confirmed by the
  first deploy, not assumed.
- Later: an archival deposit as one more source, made with upstream's
  agreement and preferably by them. The vendors' buyables catalogues have
  terms nobody published and are not mirrored by us at all.
- Later, if mirrors prove not to be enough: WebTorrent as a kind of source.

## Settled decisions

1. **Modules, not components.** Confirmed 2026-11-27. The browser component
   toolchain (jco, WASI 0.3) has open composition bugs, copies large buffers
   at component boundaries, and cannot compose an Emscripten-built RDKit.
   Interfaces are still written as typed contracts so a later move stays
   possible.
2. ~~**RDKit version: whichever builds and works.**~~ **Settled the other way
   on 2026-11-27: the candidate uses upstream's own RDKit.** The original
   reasoning was that known-working WASM builds use 2026 releases, so phase 1
   took what nixpkgs carried (2025.03.6) and had the comparators absorb the
   version artefacts.

   Phases 1 and 2 priced that: 11 precursors in 2,500 the newer RDKit refuses
   to parse, and — the expensive part — a different chirality-aware Morgan
   fingerprint for 4 molecules in 76, which changes the model's *input* and so
   its whole ranking. So the pinned versions were tried, and both build:

   | RDKit in WASM | rdchiral's 43 cases | fingerprints differing from the recording | precursors rejected | molecules matching |
   | --- | --- | --- | --- | --- |
   | 2025.03.6 (nixpkgs) | 43/43 | 4/76 | 20 | 76/76, 4 of them ranking not compared |
   | 2021.03.5 (the recording's) | 43/43 | **0/76** | **0** | **76/76, all compared in full** |
   | 2020.09.5 (upstream's pin) | 43/43 | **0/76** | **0** | **76/76, all compared in full** |

   `nix/chem` therefore builds RDKit as a *variant* — `chem.variants."<version>"`,
   with `chem` the default — and the default tracks the version the committed
   recording was made with, because that is what makes the comparison exact.
   The remaining allowance is one template at the cumulative-probability cut,
   which is the ONNX conversion's rounding and nothing to do with RDKit.

   Two consequences worth keeping:

   - The instability is between 2021 and 2025, not between 2020 and 2021: both
     old pins agree with the recording bit for bit. Upstream's deployed
     2020.09.5 is therefore a *free* choice, not a compromise.
   - WASM RDKit 2021.03.5 reproduces native conda RDKit 2021.03.5's
     chirality-aware fingerprints exactly on all 76 molecules. That is a
     stronger statement about the Emscripten build than any check available
     before, and the comparator now makes it a hard failure (below).

## What this repository is, and what it becomes

Three things live here at once, and they separate over time.

| | Now | Later |
|---|---|---|
| **The validation framework** | `verify/`, `nix/checks/`, the goldens, the fermenter flows | stays here; this is the repo's lasting job |
| **The rewritten services** | Rust crates in this repo, each its own flake, referenced as flake inputs by relative path | each in its own repository; only the *kind* of reference changes, from `path:./modules/x` to `github:.../x` |
| **The build and ingest tooling** | — | here: compiles the crates to WASM, assembles the static site, and converts reference data to the Parquet the page reads |

So the intermediate form of askcos2_amnesic is a validation framework that
also *bundles* the services it validates; the final form is the same
framework standing independently of them, plus the build that produces the
site.

**Why crates start in-repo but behind a flake.** A rewrite needs to be
iterated against the comparison that judges it, and a crate in a sibling
directory is one `nix build` away rather than a commit, a push and a lock
bump. Referencing it as a flake input anyway — `path:./modules/<name>` —
means the day it moves out, the change is one line in `flake.nix` and
nothing about how it is built, tested or compared moves with it. The
alternative, a workspace that becomes a flake later, would make that day a
refactor.

**What the framework is for after the port is done.** Upstream releases, we
re-run the comparison, and either every claim is confirmed — in which case a
new askcos2_amnesic is published against that version — or something is
refuted and the report says which module, which molecule and by how much.
That loop is the reason the goldens, the lenses and the fermenter exist, and
it is why the validation framework outlives the rewrites.

## The near-term target: upstream's `retro_minimal`

Upstream ships six module configs. Read against our pin
(`askcos2-core` c768e56), they are one file with a different boolean block at
the top: 35 modules in `modules_to_start`, of which

- **`retro_minimal` starts 15**: `retro_template_relevance`,
  `tree_search_expand_one`, `tree_search_mcts`, `tree_search_retro_star`,
  `fast_filter`, `scscore`, `value_network`, `pathway_ranker`, `cluster`,
  `count_analogs`, `pmi_calculator`, `molecular_complexity`,
  `reaction_classification`, `atom_map_rxnmapper`, `ocsr_molscribe`;
- **`retro` adds 7**: `retro_augmented_transformer`, `retro_graph2smiles`,
  `retro_retrosim`, `retro_exact_match`, `retro_template_enumeration`,
  `atom_map_indigo`, `atom_map_wln`;
- **`full` adds 13**: the three forward predictors, `context_recommender`,
  `context_quarc`, `impurity_predictor`, `general_selectivity`,
  `site_selectivity`, `solubility`, `fastsolv`,
  `solubility_fusion_cycle`, `descriptors`, `qm_descriptors`.

`retro_minimal` is the target because it is a complete retrosynthesis
planner *and* it is the set that WASM handles well: feed-forward networks
over fingerprints, plus search algorithms. Nothing in it decodes a sequence.

What is load-bearing inside it:

| Piece | Why it cannot be skipped |
|---|---|
| `retro_template_relevance` + its template set | the one-step model; everything else in the search is scaffolding around it |
| `tree_search_expand_one`, `tree_search_mcts`, `tree_search_retro_star` | the search itself: algorithm, no data files. Code to port, not data to fetch |
| buyables | the search's terminating condition, and now measured on both sides of it: with an empty Mongo increment 5's searches had to be *told* what to stop at, and with the catalog seeded they stop on a price — exact-match lookup by canonical SMILES, 0.0 meaning not purchasable, which is also what decides a node is terminal. The port needs that lookup to answer identically or its trees are a different shape, not a different score |
| `fast_filter` | prunes implausible steps. Small model, large difference in output quality |
| `scscore`, `value_network`, `molecular_complexity` | scoring and search guidance. All small |
| `historian` chemical counts | popularity, used in ranking |

**One finding that constrains the licensing story.**
`retro_template_relevance` is the only retro model with no USPTO-trained
variant: its five options in the config are `bkms_metabolic`, `pistachio`,
`pistachio_ringbreaker`, `reaxys` and `reaxys_biocatalysis`. So at the layer
that matters most there is no fully-open fallback trained on public data.
`bkms_metabolic` is free use but enzymatic only; general chemistry means
Pistachio-trained weights (also free use) or Reaxys (non-commercial, and
upstream's default). The dataset switch in the amnesic view is what makes
that a user's choice rather than ours.

## Deferred, in order, with the reason

These are TODOs, not exclusions: each appears in the amnesic view as a
greyed-out checkbox so the gap is visible.

| Deferred | Why it waits |
|---|---|
| `retro_augmented_transformer`, `retro_graph2smiles`, and the two forward transformers (`forward_wldn5`, the third forward predictor and the one the frontend asks by default, is a graph network and is ported: `docs/equivalence/forward_wldn5.md`) | they decode a sequence, so they need beam search (below). Hardest to port, and template relevance already covers one-step retro |
| `retro_retrosim` | similarity retrieval over the whole reaction corpus: the largest data dependency for the least marginal benefit here |
| the `reactions.*.json.gz` corpora | only needed to show literature precedents beside a predicted step. A good UI touch, and among the biggest files |
| `context_recommender`'s v2 models / `context_quarc` | predict reaction conditions. The v1 model, which is what the frontend asks by default, is ported (2026-12-11, `docs/equivalence/context_recommender.md`); these are other networks with other weights, one a graph network |
| `solubility`, `fastsolv`, `site_selectivity`, `general_selectivity`, `impurity_predictor`, `descriptors`, `qm_descriptors` | independent tools that share the suite. None feeds the retro search |
| `ocsr_molscribe` | image-to-structure; wanted for parity, not for a route |

### Why beam search is the dividing line

Template relevance is a classifier: one fingerprint in, one forward pass, a
distribution over a fixed template list out. One ONNX call per node the
search expands.

The Transformer and Graph2SMILES models are sequence-to-sequence: the output
is a SMILES string generated one token at a time, each token conditioned on
the ones before it. There is no single forward pass. Greedy decoding gives
one mediocre answer and derails if an early token is wrong, so retrosynthesis
wants beam search — keep the k best partial sequences, extend each by every
candidate token, score by cumulative log probability, prune back to k.

Three reasons that is a subproject rather than a step:

- **ONNX export leaves the loop behind.** What exports is the network graph;
  the beam bookkeeping, length normalisation, EOS handling and deduplication
  stay in the Python that was not exported. All of it has to be rewritten
  against encoder/decoder graphs, managing the KV cache as explicit graph
  inputs and outputs or else recomputing the whole prefix every token.
- **The arithmetic.** One prediction costs roughly `beam_width ×
  sequence_length` decoder invocations: an 80-token SMILES at beam 10 is
  about 800 calls. MCTS calls the one-step model once per expansion,
  thousands of times per search. Against one call per expansion that is three
  to four orders of magnitude more compute for the same tree — the difference
  between a tab that answers and a tab that hangs.
- **Validity.** A template applied by RDKit either yields a molecule or fails
  cleanly. A Transformer emits a string that may not parse as SMILES, so
  validation and retry logic sit on top.

## Repository layout

Directories marked "planned" do not exist yet. The rest are built; README.md
says what each holds.

```
flake.nix            inputs: upstream repos and rdchiral_cpp (flake = false), nixpkgs
nix/
  upstream/          one env per upstream module, under process-compose
  weights/           hash-pinned fetches of upstream model files + ONNX conversion
  golden/            recording upstream's answers and inputs; merging; diffing
  checks/            comparators, negative tests, schema check, benchmarks
  chem/              Emscripten build of RDKit + rdchiral_cpp
  modules/           Rust crates, native and wasm-bindgen
  data/              planned: json.gz seed files → Parquet, with provenance gating
  frontend/          planned: build of the upstream frontend with the API patch
modules/             one Rust crate per rewritten module, each with its own
                     flake, referenced by the top-level flake as
                     `path:./modules/<name>`. See "What this repository is":
                     they move to their own repositories later, and only the
                     kind of reference changes
corpus/              test inputs per module
golden/              recorded upstream answers, committed
interfaces/          the written contract per module, checked against upstream
docs/equivalence/    one page per component: what was compared with upstream,
                     the measured bound, and what was set aside. Linked from
                     the component table in README.md
web/                 planned: the two views, API adapter, job runner, cache,
                     session state, dataset registry, debug recorder, telemetry
verify/              the verification flow, with a flake of its own: both stacks
                     on a Linux box under ferment, compared (docs/fermenter.md)
```

Two directories are deliberately at arm's length from the rest:

- **`verify/`** has its own flake and lock and is not mentioned in the
  top-level one, so nobody who wants askcos in a tab has to know what ferment
  is — and `nix flake check` never evaluates it.
- **`modules/<name>`** each have their own flake, so a crate is built,
  tested and compared exactly as it will be once it lives in its own
  repository. The top-level flake names them by relative path today and by
  URL later; nothing else about them changes.

## Equivalence testing

Per module, three derivations compared at the module's JSON API:

1. **Golden**: upstream source + weights + corpus → recorded responses. Built
   on the amd64 box as a Nix remote builder; cached until an input changes.
   The amd64 box does more than build: [docs/fermenter.md](docs/fermenter.md) is how to use ferment for
   standing both stacks up there under
   [ferment](https://github.com/MatrixManAtYrService/ferment) and comparing
   them as arms of one experiment, which is also where the gateway's own
   behaviour and tree search become testable. That work is the *verification
   flow*, kept apart under `verify/` with its own flake, and nothing else in
   this repo depends on it.
2. **Candidate**: WASM module + same corpus → responses.
3. **Compare**: a flake check using a per-module comparator (absolute and
   relative score tolerance, canonical-SMILES equality, top-k rank agreement
   with explicit tie handling).

The comparator for a module compares in three stages, each meaningful only if
the one before it held: provenance, that the logits were computed from the
chemistry module's *own* fingerprints; the candidate's model input against
upstream's, recorded from inside upstream's own environment; and only then the
output. See the header of `nix/checks/compare_templ_rel.mjs`, which states what
is compared, what is set aside, and why.

The model's input belongs to the candidate. The fingerprint comes from the
WASM module and the logits are computed from *that*, because in a browser
there is no other RDKit — building the fingerprint natively instead would feed
the candidate a vector it never sees, and would hide a difference between the
two RDKits rather than showing it. The harness has no native RDKit at all.

Stage 2 carries the weight, and how much depends on the versions. When the
candidate's RDKit is the recording's, a fingerprint difference is a *failure*:
the same version, native and under Emscripten, must agree. When the versions
differ it is an artefact the comparator reports and allows, and the ranking
below it is not comparable at all, so only the chemistry is checked. Settled
decision 2 above is why the first case is now the usual one.

Every comparator needs a negative test beside it. A comparator that passes
everything is indistinguishable from a correct port, and the artefact
allowances in the template relevance comparator were added after seeing real
divergence — exactly the circumstances in which an allowance can quietly
swallow a bug. `negative-<module>` perturbs the recording seven ways and fails
unless each is rejected. Two of them are aimed at branches the current
configuration does not otherwise reach: one fakes a recording from another
RDKit so the "ranking not comparable" branch is exercised anyway, and one moves
a bit of upstream's recorded fingerprint, which must be rejected now that the
versions agree.

Supporting checks:

- **Golden vs previous golden** on every input bump, to see whether upstream
  behaviour changed at all before looking at the clone.
- **Schema check**: extract the request and response models from
  `askcos2_core/wrappers/` and compare with the module's interface.
- **Template round-trip**: extract a template from a mapped reaction, apply
  it, recover the reactants. `rdchiral_plus` publishes a 50,016-template
  benchmark of this kind; reported, not yet examined.
- **Bulk identity**: tens of thousands of SMILES through native and WASM
  RDKit, asserting identical canonical SMILES. The Pyodide RDKit port used
  this method on 20,214 molecules.
- **Browser suite**: a small headless-browser run outside the pure build, for
  WebGPU and other paths the sandbox does not exercise. Phase 2c built the
  page and both halves of the comparison (`.#browser-page`, `.#digest-templ-rel`,
  `.#diff-digest`) and drove them by hand; only the headless runner is missing.

Corpus seeds: `askcos2_core/tests/wrappers/<module>/` JSON cases,
`askcos2_core/examples/chembl_100.txt`, plus generated molecules.

Tree searches are wall-clock bounded and not comparable by output. Test them
against stubbed, deterministic expansions and by properties (routes valid,
leaves buyable).

## Upstream bump procedure

1. Update the flake input.
2. Re-record for affected modules only (`nix run .#golden-<module>`, with the
   native stack up).
3. Read the golden-vs-previous-golden diff (`nix run .#diff-golden -- <old>
   <new>`) and the schema check (`nix flake check`, or
   `nix run .#schema-<module>`).
4. If behaviour changed, extend the corpus to cover it, then fix the module
   until the comparison passes.
5. If source changed but outputs did not, read the source diff and decide
   whether the corpus has a gap.
6. Update the component table in README.md and the affected pages in
   `docs/equivalence/`: the upstream pin the table names, and any bound
   that moved.

## Licensing and provenance

Reported by the review from the ASKCOS papers; verify file by file before any
public hosting.

How a user reaches each tier is a switch in the amnesic view, not a build
flag: see "The two views". The last column is that switch's starting state.

| Item | Reported terms | In the hosted page |
|---|---|---|
| ASKCOS code, frontend | MIT | on |
| Fast filter, SCScore weights | MIT | on |
| Template relevance: BKMS | Free use | on |
| Template relevance: Pistachio, Pistachio ring-breaker | Free use, as reported and not confirmed | off; a link or the amnesic view enables it (changed 2026-12-07) |
| Template relevance: Reaxys, Reaxys biocatalysis, and their template sets | CC BY-NC 4.0 | off; a link or the amnesic view enables it, and approving the init screen accepts the terms shown there |
| CAS-derived models and data | MLPDS members only | greyed out, with a link saying how to self-host it |
| RXNMapper weights | MIT: the model ships inside the `rxnmapper` 0.3.0 wheel, whose LICENSE is MIT (read 2026-12-12) | on where the module is chosen |
| Seed data files (chemicals, reactions, templates, buyables) | partly established — see below | the `open` ones on; the rest follow their tier |

The review says data derived from Reaxys, Pistachio or CAS must not be
redistributed. **Measured 2026-11-29**, while building the fermenter's seed
store (`verify/askcos_verify/datasets.py`): upstream's own
`scripts/download_data.sh` fetches twenty files, 776 MB in all, with no
credentials — and they *do* include Pistachio and Reaxys records, not only
abstracted templates (`reactions.pistachio.json.gz` 36 MB,
`historian.pistachio.json.gz` 12 MB, `retro.templates.reaxys.json.gz` 36 MB).
So the question is not whether upstream publishes them but what may be done
with them downstream, which is still unresolved. Those files are tiered
`unverified` and `noncommercial` rather than `open` until it is. Meanwhile:
every Parquet row carries a provenance column, and the export step refuses
untagged or disallowed sources.

The spike used the `reaxys` model. Phase 1 switches to `bkms_metabolic`
(146 MB) or `pistachio_ringbreaker` (125 MB) so nothing built by default is
non-commercial.

## Browser targets

- **Chrome is the primary target.** It has 64-bit WASM memory and grants
  persistent storage readily.
- **Firefox** should work; persistent storage prompts the user.
- **Safari is best-effort.** The review reports that 64-bit WASM memory is
  only in a beta, which leaves a 4 GB ceiling, and that Safari evicts site
  storage after seven days without interaction.
- ~~The site is served from one origin over HTTPS with the cross-origin
  isolation headers that WASM threads require.~~ The runtime is
  single-threaded and the hosted page is to run without those headers, with
  its data on another origin ("A link that builds a local world"). The LAN
  build still sends them.
- Keep each worker's working set under 4 GB regardless.

## Phases

Each phase ends with something that can be demonstrated.

**And each phase ends by updating the component table.** README.md opens with
a table of every upstream component — the 35 modules, what the gateway does
itself, and the runtime underneath — saying what stands in for it in the tab
(ported, compiled, converted, external), whether that is done, and how closely
it has been measured to agree with upstream. It is the to-do list for
everything below, and it is what somebody reads to decide whether a difference
they see in the tab is rounding or a degradation, before they decide to use
this at all. So it is kept true as work lands, not reconstructed at the end:

- A module's work is not finished until its row is updated. A row moves to ◑
  when the port is checked against a recording or a transcription of
  upstream, and to ✅ only when an experiment under `verify/` has confirmed it
  against the running service.
- A number or phrase goes in the last column only with a page behind it in
  `docs/equivalence/`, and the cell links to that page.
  `docs/equivalence/README.md` lists what a page must say: the claims in
  order, the bound and why it cannot be tighter, the corpus, every allowance
  counted, the negative test, what was not covered, and how to re-run it.
- When a measurement changes — a new corpus, a new RDKit, an upstream bump —
  the page and the cell change in the same commit as the code that changed
  it. "Upstream bump procedure" ends there too.
- A component found while reading upstream that is not in the table gets a
  row before it gets any code. Writing the table already found two the plan
  had not named: `tree_search/multi_target` and `tree_optimizer`.

The table is maintained by hand for now. The amnesic view's fifth panel is
meant to be a readout of the verification flow, and when it exists the table
should be generated from the same source rather than kept beside it.

### 0. Skeleton — done

- Flake with the six working-set repos, `askcos2_core` and the frontend as
  inputs. `rdchiral_cpp` was added as an input too, for phase 1.
- Upstream envs for those six, runnable under process-compose for local use.
- Exit: `nix run` brings up the unmodified upstream working set natively.
  **Met.** `nix run .#upstream-stack` starts Mongo, the six modules and the
  gateway; `nix run .#upstream-smoke` gets a correct answer from each, the
  gateway reports six modules ready, and a tree search runs. Fast filter
  matched upstream's documented sample to seven digits.

  Learned while building it:
  - The environments are resolved by micromamba and pip at first run into a
    state directory, not built as derivations. They are therefore not
    reproducible, which is why they are not the golden reference.
  - Two modules needed `libcxx<15` on macOS on top of the spike's
    substitutions: conda-forge's `rdkit` 2021.03.5 build for macOS needs a
    symbol newer libc++ dropped, and without the pin `rdBase.so` fails to
    load.
  - A stale `mongod` or module process from a previous run blocks the next
    one; mongo now restarts on failure, which resolves the race.
  - `process-compose`'s client subcommands reject the `-f` that `up` needs, so
    the wrapper passes it only for `up`.

### 1. De-risk the chemistry (go / no-go) — done, go

- Emscripten build of RDKit's reaction code plus `rdchiral_cpp` as one module.
  The review cites a 2026 project that compiled twenty RDKit libraries to
  WASM at reported native speed, which makes this look tractable.
- Template relevance for one freely usable template set in a browser tab:
  ONNX inference plus template application.
- Measure output differences against upstream's pinned RDKit and record which
  are version artefacts.
- Exit: output matches golden for the corpus within the comparator, at a
  speed worth using. **Met**, so the fallback below was not needed and the
  Pyodide baseline was not built.

What was built and measured:

- `nix/chem` compiles RDKit 2025.03.6 and `rdchiral_cpp` to one Emscripten
  module with an embind surface covering what the working set calls. It passes
  rdchiral's own 43 test cases, each run three times.
- `modules/template_relevance` is the first ported module: the handler's
  ranking, truncation, filtering and precursor bookkeeping in Rust, with
  chemistry behind a callback so the same code runs natively and in a browser.
  Ten unit tests cover upstream's quirks, including the shared-dict behaviour
  that makes every precursor of one template report the same `tforms` and
  `num_examples`.
- `nix/weights` converts a `.mar` archive to ONNX using the archive's own
  `models.py`, and refuses to install unless the graph matches PyTorch. For
  `bkms_metabolic`: 7,984 templates, `fp_size` 2048, radius 2, maximum logit
  difference 6.3e-5.
- For the 25-molecule corpus, the candidate matches upstream on all 25: same
  templates in the same order, same precursors per template, scores within
  1e-4. A negative test (`nix run .#negative-templ-rel`) perturbs the
  recording four ways and fails unless the comparator rejects each, so the
  match is not a comparator that passes everything.
- Speed, excluding inference: median 75 ms per molecule, mean 135 ms, max
  485 ms, against 5 to 6 seconds for the same work with pure-Python rdchiral.
  Tree search is affordable.

Version differences found, as this phase was meant to:

- Upstream's pinned RDKit accepts and writes hypervalent phosphorus, for
  example `CCO[PH](=O)(=O)O`; RDKit 2025 rejects it ("Explicit valence for
  atom P, 7, is greater than permitted"). 11 of roughly 2,500 precursors in
  the corpus are of this kind, all from BKMS phosphate templates, and the
  candidate produces nothing for those templates. The comparator sets them
  aside and reports the count. Note that these precursors are chemically wrong
  anyway; the newer RDKit is not the one in error.
- Nothing else differed: canonical SMILES and fingerprint bits were identical
  between native RDKit 2021 and WASM RDKit 2025 for every molecule in the
  corpus.

What the comparator must absorb, learned here:

- **Order within one template's outcomes is not comparable.** It comes from
  rdchiral's internal iteration, and the two sides run different rdchiral
  implementations. Comparing by template rank, with each template's precursors
  as a set, is the meaningful comparison; comparing the flat precursor list
  reported two thirds of the corpus as failing for no real reason.
- **Score tolerance must cover the ONNX conversion**, whose own logit
  difference carries through softmax; 1e-5 was too tight, 1e-4 holds.
- **Both sides must be canonicalised with the candidate's RDKit** before
  comparison, so a difference in how a newer RDKit writes a molecule does not
  read as a chemistry difference.

### 2. Equivalence harness — built, except the x86 reference

Exit: `nix flake check` fails for a deliberately broken module and passes for
the phase 1 module. **Met**, with seven checks, all sandboxed.

The reference stays the native stack for now, by choice: recording is a manual
step whose output is committed, and the comparison then runs against the
committed file. That inverts the original plan, which assumed the golden had
to be a derivation before the comparison could be a check, and it was worth
inverting — a committed recording is reproducible input, so the comparison,
the negative test and the schema check all run in the sandbox today.

Built:

- **Per-module harness** (`nix/checks/default.nix`). One entry per ported
  module generates five commands (`golden-`, `compare-`, `bench-`,
  `negative-`, `schema-`) and three checks (`compare-`, `negative-`,
  `schema-`). Adding a module is one attribute set.
- **Recording in two halves.** The service's answers over HTTP, and what
  upstream's *own* RDKit made of the corpus first: canonical SMILES and
  fingerprint bits, taken from inside the module's environment through a new
  `upstream-python-<module>` launcher. The second half turned out to be
  essential; see the fingerprint finding below.
- **Schema check** (`nix/checks/schema_check.py`). Parses the gateway's
  pydantic models and the serving handler with `ast`, never importing them,
  and compares both against a written contract in `interfaces/`. It also
  checks the candidate's own defaults, and that the handler still builds the
  pseudo-molecule SMARTS the candidate reproduces. It found no drift at the
  current pins, and rejects six kinds of deliberate drift, including an
  upstream field the contract does not mention — the case that matters on a
  bump, because the candidate would silently ignore it.
- **`diff-golden`** (`nix/golden/diff_golden.py`), step 3 of the bump
  procedure: compares two recordings by template id, so an appearing or
  disappearing template does not misalign everything after it. Verified both
  ways: identical on a re-recording, and reporting exactly the injected
  changes on a doctored one.
- **Corpus grown to 76 molecules**, from 25: isotopes, radicals, meso
  compounds, symmetric and bridged rings, multi-part inputs, several
  phosphorus and sulfur oxidation states, and 30 more from upstream's own
  `chembl_100.txt`. The three findings below all came from the molecules the
  smaller corpus did not have.

Still to do, deferred:

- Golden derivations for the six modules on x86_64-linux at upstream's exact
  pins. The old stacks are conda-based upstream, so start from pinned
  conda-forge packages; other Nix packaging routes are unresearched. The
  rdchiral finding below says what this buys.

### What phase 2 found

**The fingerprint is not stable across RDKit versions.** For 4 of 76
molecules, upstream's RDKit 2021.03.5 and the candidate's 2025.03.6 produce
*the same canonical SMILES* but *different* chirality-aware Morgan
fingerprints: `[2H]OC(=O)C`, `O[C@H]1CC[C@@H](O)CC1`,
`C[C@H](O)[C@H](O)[C@H](O)C` and `[H][H]`, each differing in 2 to 5 bits.
Isotopes and multiple stereocentres are the pattern. The consequence is larger
than the phosphorus artefact from phase 1: the network is fed a different
vector, so its scores and therefore the whole ranking differ. Nothing
downstream of the input can be compared for those molecules, so the comparator
checks only the chemistry for them and says so.

This put a number on settled decision 2 ("whichever RDKit builds and works"):
it cost exact ranking equivalence for roughly 5% of molecules, concentrated in
the stereochemistry that is the point of rdchiral. **That is why the decision
was reversed the same day**: RDKit at upstream's pins does build under
Emscripten, and at the recording's version the divergence is zero. The table
in settled decision 2 has the measurements; the rest of this section describes
what the 2025 build cost, which is now history rather than a standing
allowance. The comparator keeps the allowance, because a bump to a newer RDKit
would bring it straight back.

**Truncation by cumulative probability is a knife edge.** One template in the
corpus is included by upstream and not by the candidate because the cumulative
probability reaches 0.999 one position earlier: 0.998999946578 against a
threshold of 0.999, a margin of 5.3e-8. That margin is the ONNX conversion's
rounding, not a porting mistake, so the comparator sets aside a trailing
template whose rank sits that close to the cut, and counts it.

**Per-template precursor attribution is not comparable when rankings differ.**
Both sides credit a precursor to the first template, by rank, that produced
it, so a different ranking moves precursors between templates even when the
chemistry is identical. A comparator that compares per-template sets in that
situation reports differences that are not there; this cost one false
"rdchiral_cpp produces fewer outcomes" conclusion before it was understood.
Applying the template afresh and asking whether the candidate's chemistry can
reach what upstream attributed to it sidesteps the attribution entirely, and
is what the comparator now does.

**This machine cannot run upstream's rdchiral pin at all.** conda-forge has
`rdchiral_cpp` for osx-arm64 only at 1.1.5, which requires Python 3.11 or
newer and RDKit 2026.09 — incompatible with upstream's Python 3.8 and RDKit
2020.09.5. linux-64 carries 1.1.1 and 1.1.2 builds for Python 3.8 against
RDKit 2020.09.5, which is what upstream actually deploys. So the ARM recording
necessarily uses pure-Python rdchiral, and is not the reference for template
application. This is the concrete argument for the x86 golden work, and it
also means a template-application difference seen here cannot be attributed
with confidence until that exists.

### 2b. RDKit at upstream's pin, under Emscripten — done

Settled decision 2 above records the outcome and the numbers. What it took,
for whoever next moves a pin:

- `nix/chem/rdkit.nix` is a function of `{ version, hash, boost, extraCmakeFlags,
  extraPostPatch }`, so a version is an argument rather than an edit.
  `nix/chem/default.nix` names the three that exist. Taking nixpkgs' `src` and
  `patches` is still possible, and is how the 2025 variant is built.
- **Boost has to be of the era.** nixpkgs' current boost no longer has headers
  these releases use, and `boost177` is a `throw` ("removed as obsolete").
  `boost178` is the oldest that still exists and it works.
- **CMake 4 is not the problem it looks like.** The deprecation warning about
  `cmake_minimum_required` is only a warning, and the removal of `FindBoost`
  does not bite because RDKit of this era finds boost in config mode anyway,
  given `Boost_DIR`.
- **Two downloads have to be headed off.** The 2025 build already needed
  `rapidjson` symlinked in and `find_package(Catch2 3)` stubbed. These
  releases instead add `External/catch` unconditionally and fetch Catch2 v2 if
  it is absent, C++ tests off or not; `-DCATCH_DIR=${catch2}/include/catch2`
  satisfies the existence check, and nothing links against it.
- **They build two WASM-only drawing backends.** `MolDraw2DJS.cpp` and
  `DrawTextJS.cpp` include embind's headers, which now require C++17, while
  RDKit of this era sets `CMAKE_CXX_STANDARD 11` with a plain `set()` that a
  `-D` cannot override. Raising the standard in the file is a dead end: its own
  code uses `std::binary_function`, which C++17 removed. Dropping those two
  sources is the fix — only RDKit's own MinimalLib uses them, and nothing here
  draws molecules.
- Nothing else needed changing: the same flags, the same exception model
  (`-fwasm-exceptions`), the same embind surface, and `chem.cpp` at C++20
  links against RDKit compiled as C++11 without complaint.
- **It costs nothing in speed.** Back to back on the same machine and corpus,
  2021.03.5 ran at a median of 132 ms per molecule against 2025.03.6's 146 ms,
  each repeated. Both figures are about twice the 75 ms recorded in phase 1
  because the machine was busy; the version comparison is the part that holds.

The harness changed with it, in a way worth keeping:

- **The fingerprint now comes from the WASM module** (`nix/checks/wasm_inputs.mjs`),
  and the logits are computed from that. Previously the logits were computed
  from a *native* fingerprint, which meant the candidate was scored on a
  vector it would never see in a browser, and a difference between the two
  RDKits was invisible at exactly the point it mattered. The harness now has
  no native RDKit at all.
- **Comparator stage 1 became a provenance check** and stage 2 became the
  strong one. The old stage 1 compared WASM against whatever RDKit nixpkgs
  carried, which only ever tested the two versions against each other; stage 2
  compares against upstream's own recorded fingerprints, and at the same
  version a difference is now a failure rather than a note.
- **The negative test grew a seventh perturbation** and learned to make its
  own `ok*` molecule, because with the versions agreeing there are none to
  borrow.

### 2c. A tab, for the first time — done

Everything up to here ran under node. The premise is a browser, so before
porting more modules the page was built: `nix run .#browser-page` serves
`nix/browser/` and one retro step runs in a tab with the host serving files
and nothing else. It works, and the numbers are these:

| | |
| --- | --- |
| page, uncompressed | 174 MB, of which the ONNX graph is 157 MB |
| ONNX Runtime Web, CPU-WASM bundle | 12 MB |
| chemistry module (RDKit 2021.03.5 + rdchiral_cpp) | 1.3 MB wasm, ready in 19 ms |
| template relevance module | 211 KB wasm, ready in 5 ms |
| session create, 157 MB graph | 1.3 s |
| templates.jsonl parsed into the module | 187 ms for 7,984 templates |
| JS heap once loaded | ~180 MB |
| one molecule (aspirin) | 177 ms: fingerprint 44, inference 12, templates 121 |
| the 76-molecule corpus | 14.3 s, median 121 ms, max 1.36 s |

**The browser is not slower than node.** Median 121 ms in the tab against
132 ms under node on the same corpus and machine. Inference is not the cost;
template application is, as it was natively.

**ONNX Runtime Web agrees with onnxruntime-python.** This was the one thing
that could not be checked without a browser, so it is checked properly: the
page and a node run share `nix/browser/pipeline.mjs` and differ in exactly one
thing — where the logits come from — and each writes a digest of its answers.
`nix run .#diff-digest` compares them. All 76 molecules give the same answer:
the same templates in the same order with the same precursors.

The one difference is worth recording, because it is the same class of thing
as the ONNX conversion's rounding. Max absolute logit difference between the
two backends is **5.7e-06** over 7,984 outputs. For one molecule that is
enough to swap two templates whose logits sit 9.5e-07 apart, at positions 563
and 564. Neither produces a precursor, so the answer is identical — but a
template's `template_rank` counts every template above it, applied or not, so
one returned template's rank number moves by one. The digest therefore hashes
the answer (ordered template ids and their precursor sets) and carries the
rank numbers beside it, so a diff reports a float-tie shift instead of failing
on it. A real reordering still fails, because the ids are in the hash.

Not done, and the reason the browser suite stays listed below: this was driven
by hand through Chrome rather than headlessly. The pieces a headless check
needs now exist — the page posts its digest to the server, and `diff-digest`
compares the two — so what is missing is the runner, not the method.

### 3. Reference data

What a planner needs and nothing more, because nothing is being retrained:
the template sets that go with the weights, a buyables catalog, and the
historian's counts.

- Build step: seed `json.gz` → Parquet with a provenance column, sorted by
  lookup key. The source is the stash on the drive, not a fetch
  (`verify/askcos_verify/datasets.py`), so the build is reproducible without
  the internet and every row's tier is known before it is written.
- Lookup API for buyables, chemicals (historian) and retro templates. All
  lookups batched; buyables held whole in memory.
- **Not** the `reactions.*` corpora: they display literature precedents and
  feed `retro_retrosim`, both deferred, and they are among the largest files.
- Choose row-group size by measurement. General guidance is 10 to 50 MB for
  scans; point lookups may want smaller. The failure mode to avoid is many
  serial range requests per query.
- Exit: lookups match Mongo for the corpus, measured against the fermenter's
  own seeded Mongo (`verify/experiments/seed_mongo.py`, which loads the same
  files the Parquet is built from); sizes, request counts and latencies
  recorded.

**The buyables are done, and the measurement changed what should ship.**
`askcos_verify.buyables` converts upstream's four seed files into one Parquet
(see [the pricer's page](docs/equivalence/pricer.md)): 739,719 rows, 38.9 MB
with zstd, sorted by `smiles`. The sizes per column say what to ship:

| Column | Compressed | |
|---|---|---|
| `_id` | 25.15 MB | upstream's sha256 per row: random hex, so it does not compress, and **two thirds of the file** |
| `properties` | 5.56 MB | vendor links; nothing on the default search path reads them |
| `smiles` | 3.44 MB | |
| `arrival`, `ppg`, `source`, `file`, `lead_time` | 4.71 MB | |

So the three columns the pricer answers with — `smiles`, `ppg`, `source` —
are **5.42 MB for the whole catalogue**, and the rest is there to make a
difference against Mongo attributable to a row. The page gets the slim file;
the full one is the verification artifact. Both are written, and the slim one
did not get an argument that a difference cannot enter: `buyables.projects`
compares the two files **row by row by position**, so a dropped column that
quietly reordered rows — and so moved a tied molecule's vendor — would be a
refutation rather than a thing nobody looked at. Run 44: 739,719 rows both
sides, 0 differ.

Row-group size turned out not to be the lever the guidance suggests: 10,000
and 50,000 rows give the same size to two decimal places and the same lookup
time, while 200,000 is three times slower per point lookup. 50,000 is the
default, and the number to revisit is which columns ship rather than how they
are grouped.

**Decided, 2026-12-01: DuckDB-WASM reads it, for every collection including
this one.** The measurements above made the question worth asking, and the
answer came back the other way from what they suggest on their own.

The buyables are 5.42 MB and want an exact-match lookup on one string column,
which is a hash map. DuckDB-WASM is 34 MB of engine (plus the 3.0 MB Parquet
extension found while wiring it up, below), so on the pricer alone it is
several times the page weight of the data it reads, and two cheaper options
existed: a small Parquet reader with an index built once at load, or a
purpose-built format for the buyables. **Neither was chosen.** The decision was
made on uniformity rather than on bytes: one engine and one access pattern
across every component costs less to hold in your head than three, and the
historian and the template sets are bigger and will want real queries anyway.
Where this repository can choose, it buys **less cognitive complexity at the
price of some computational complexity**, and spends the other way only once a
measurement says it must.

**And it is measured in the place it ships, run 49**: a headless browser tab
answers the 250-molecule corpus exactly as upstream's running service does,
over a 5.42 MB file it downloaded over HTTP and counted 739,719 rows in for
itself — with the engine in a worker through the async API and the parquet
extension installed from the page's own origin, since a browser has no HOME
for DuckDB to search. Run 48 had made the same claim under node; the pair
differ in those three things and in nothing else, same SQL file and same
crate, so a difference between them would have been about the place rather
than the code.

The timings, which are not a performance claim — one cold query each on a box
running three VMs — but are the first numbers of any kind for this engine
here: the engine up in 4.6 s, the 5.42 MB catalogue fetched in 104 ms, one
query over all 250 molecules in 1.6 s, the rules over the matched rows in
44 ms. The pricer page serves **37 MB** in all, 34 of it engine and 3.0 the
extension.

**What landed with it.** `modules/pricer` (the rules in Rust, 16 tests),
`nix/pricer` (the SQL, which is `async` throughout and awaits a `query`
function, so it does not know whether the blocking or the async DuckDB API ran
it — one copy serving both is what that `await` buys), `nix/duckdb` (the
engine, pinned in a node target and a browser one, with Arrow and its three
dependencies bundled offline by esbuild because duckdb-wasm ships none of
them), and `nix/browser/pricer.html` (the page itself, with the extension
served from its own origin).

One surprise worth the line it takes: **Parquet is not in the engine.** At
duckdb-wasm 1.32.0 `read_parquet` autoloads a 3.0 MB extension from
extensions.duckdb.org on first use — a runtime fetch from a third party, in a
repository whose inputs are pinned, on a machine whose VM has no egress. So the
extension is pinned as well and laid out as the HOME-shaped tree DuckDB
searches before it reaches for the network, with autoinstall and autoload
turned off so that a missing extension is an error rather than a download. That
makes the engine's real page weight **34 MB plus 3 MB**, which is the honest
version of the number this decision was made against.

So the optimisation is deliberately deferred rather than ruled out, and this is
the shape the later measurement would attack: the pricer reads three columns of
one table by equality, which is the one query in the system that needs nothing
a SQL engine provides. If page weight or cold start turns out to matter — both
are phase-9 measurements, not guesses to make now — the thing to try is
dropping DuckDB **for the buyables only**, keeping the file and the rules
exactly as they are. That is cheap to try precisely because of what is already
settled: the file is the one `askcos_verify.buyables` writes, the lookup rules
are the ones [the pricer's page](docs/equivalence/pricer.md) states and
`verify/tests/test_pricer.py` pins, and the arm that judges an implementation
is already in `pricer_matches.py` — a replacement reader points at the same
three claims and either confirms them or does not.

### 4. The leaf models of `retro_minimal`

Every model in the target set is a feed-forward network over fingerprints or
descriptors, which is why this phase is tractable and why the sequence models
are not here.

**Read first, 2026-11-29, and it shrank the phase from six models to two.**
The list below was written from upstream's module config. Reading each
module's own repository, and what actually gets called on the path a tree
search takes, gives this:

| Model | Weights | Format | Needed for `retro_minimal`? |
|---|---|---|---|
| `retro_template_relevance` | `.mar`, Dropbox, pinned | PyTorch | **yes** — done in phase 1, ONNX opset 13 |
| `fast_filter` | **in its repo**, 56 MB | TF/Keras SavedModel, *two* inputs | **yes** — `expand_one` calls it whenever `use_fast_filter`, which defaults true |
| `scscore` | **in its repo**, 2.7 MB | **pickle of numpy arrays** | **yes** — `expand_one` calls it unconditionally, for every precursor of every expansion |
| `value_network` | not a flake input | — | no — Retro\* only, and Retro\* is not the near-term target |
| `molecular_complexity` | not a flake input | — | no — only reached through `complexity_distance_guidance`, which defaults false |
| `atom_map_rxnmapper` | HuggingFace, via `rxnmapper==0.3.0` | ALBERT transformer | no — the searches of increments 5 run without it up at all. Defer it to phase 8 with the other transformers |

So two models to port, and both are easier than the phase assumed:

- **Their weights are already pinned**, in the module repositories the flake
  already has as inputs. No new Dropbox URLs, no unconfirmed hashes, no
  `.mar` unpacking. `nix/weights` stays for template relevance alone.
- **`scscore` needs no ONNX at all.** The pickle is pairs of weight and bias
  arrays; `apply` is a matmul, a ReLU between layers, and a scaled sigmoid —
  about fifteen lines. The build step reads the pickle once and writes the
  arrays out; the port is arithmetic.
- **`fast_filter` looked like the one real conversion**: `tf2onnx` over a
  Keras SavedModel whose call signature takes two 2048-bit fingerprints, the
  product and the difference `pfp - rfp`. It was not — see the note below the
  exit criteria. The call signature is right, and it is the thing that made
  the port tractable: the model is two towers, five highway blocks and a dot
  product.

**Three quirks found while reading, each of which an equivalent port has to
reproduce** — they are the whole reason the comparison runs at the service
boundary rather than on the networks alone:

- `scscore`'s sigmoid is **clamped**: exactly `0` below −10 and exactly `1`
  above 10, not the real function. A true sigmoid differs by about 4.5e-5 at
  the edges, which is larger than the tolerance the template-relevance
  comparison uses.
- a molecule whose fingerprint is **all zeros scores 0.0**, not the sigmoid's
  floor of 1.0 — so an unparseable SMILES is a special case, not a number the
  network produced. Both the single and the batch path do this, which is worth
  knowing because they are otherwise written twice.
- a **multi-component SMILES takes the maximum** over its components.

And the fingerprints differ per model, which a shared helper would quietly get
wrong: template relevance uses 2048 bits, radius 2, **with** chirality;
`scscore` 1024 bits, radius 2, with chirality; `fast_filter` 2048 bits,
radius 2, **without** chirality and without features.

- Template relevance ships five template sets and no USPTO-trained variant,
  so which one a build defaults to is a licensing decision, not a technical
  one: `bkms_metabolic` (free use, enzymatic only) or `pistachio` (free use,
  general) by default, with `reaxys` behind the dataset switch.
- Exit: each passes its comparison against the upstream service it replaces,
  on x86_64, through the fermenter, and its row in README.md's component
  table carries the measured bound with a page in `docs/equivalence/`.

**Phase 4 done, 2026-11-30.** Both models pass against the running service.

**`fast_filter` done (run 33), and it is a port rather than the conversion
this phase planned.** `tf2onnx` segfaults on import on aarch64-darwin, so a
conversion derivation could not build on the laptop and would have made the
whole browser bundle linux-only; and the graph is eleven matmuls with no
custom ops, so the port is arithmetic. TensorFlow stays a build input for
reading the checkpoint, which it does on both platforms. Measured: the same
keep-or-discard decision for all 287 reactions, scores within 3.87e-6 of the
single route and 3.10e-6 of the batch one, upstream's own two routes 8.94e-7
apart. [docs/equivalence/fast_filter.md](docs/equivalence/fast_filter.md) has
the rest, including why its probes had to be fingerprints of real reactions.

**`scscore` done, 2026-11-29 (run 29).** Within 5.2e-7 of the running service
over 76 molecules, 0 unscored, and upstream's own two routes differ by 4.3e-7
— so the bound is a bound and not a rounding of equality;
[docs/equivalence/scscore.md](docs/equivalence/scscore.md) has the three
figures and what they mean. One decision it hands to phase 5: the comparison
is against upstream's **single** `/scscore` route, while `expand_one` calls the
**batch** one. The difference is immaterial at these magnitudes, but the ported
`expand_one` should be held to the route it actually uses. `fast_filter`
remains, and is the one real conversion.

### 5. Orchestration: the search itself

- `tree_search_expand_one`, `tree_search_mcts`, `tree_search_retro_star`, and
  the gateway logic they lean on: the retro controller, the pricer, banned
  lists, `pathway_ranker`, `cluster`, `count_analogs`, `pmi_calculator`,
  `reaction_classification`.
- No data files of their own: this is algorithm to port, and the one external
  thing it needs is the buyables catalog, without which a search never
  reaches purchasable material.
- Job runner and session-state store.
- The comparison for this exists already and runs on the box
  (`verify/experiments/tree_search_matches.py`): upstream's MCTS against a
  fixed expander, so a difference is the search's rather than the model's.
- **`tree_search_mcts` is measured** (runs 59 and 60, 2026-12-02, which
  re-measured runs 55 and 56 under the stronger lens below):
  `modules/mcts` against upstream's own search over the table, once with a
  buyables list and once against the seeded catalogue, all six claims
  confirmed both times —
  the same graph, the same steps, the same questions in the same order, the
  same four routes, and no score difference at all. The recording needs no
  recorder inside upstream's process, because everything the search's callees
  told it is in the answer upstream gives back;
  `docs/equivalence/tree_search.md` carries the numbers, the five deliberate
  divergences and the named gaps. The route-level amplification gap was
  unchanged by it — the table is too small to ask the question — and is
  closed, as far as a table can close it, by the next item.
- **Both planners are measured over generated tables, with no stack**
  (2026-12-02, `askcos-verify fuzz`, on the laptop): upstream's own planner
  class run in its own process with its callees answering from a table
  (`nix/golden/search_in_process.py`), over 100 tables for MCTS and 33 for
  Retro\*, at every iteration budget up to exhaustion — 6,533 and 8,279
  searches. No search
  differs between upstream and the port once one fault was fixed, and that
  fault is the reason to keep the instrument: the port's route enumeration
  built a whole cartesian product before cutting it to `max_trees`, and ran
  out of memory on a search upstream answered in seconds. The amplification
  arm now has a partial regime to look at. At the ports' measured error of
  1e-4, MCTS loses no route and changes order only where scores tie exactly;
  Retro\* changes order at 41% of budgets and changed the routes found at one
  budget of 2,139. That is the "`Routes` first, `Explored` second" decision
  below borne out by measurement, with one sharpening: for Retro\* driven by
  the port's own scores, `Routes` has to be a set comparison with a stated
  allowance, not an identity. `verify/README.md`, "Many tables, with no
  stack", has the numbers and the cautions about reading them. Still open: the
  same question under a real model's score distribution, and this run on
  x86_64 at upstream's own pins.
- **`expand_one` is measured** (run 54, 2026-12-02): upstream's own
  controller with its six callees recorded, the port replaying them, 2,025
  outcomes over 75 molecules agreeing on precursors, order, properties and
  ranks, with scores within 4.4e-16 relative. Same replay seam as the search
  above it. `docs/equivalence/expand_one.md` carries the numbers and the
  named gaps; item 11 below is the one that excludes molecules by
  construction.
- **`tree_search_retro_star` is measured** (run 58, 2026-12-02):
  `modules/retro_star` against upstream's own planner over the same table,
  all six claims confirmed — five iterations, the same graph, the same
  questions, the same four routes, no score difference at all. The value
  network is refused rather than stood in for, so it stays ☐ on its own row.
  The two planners share their path enumeration (`utils.py`, byte-identical
  between the repos) and nothing else; the port keeps one copy of it, in
  `modules/search_graph`, which both depend on.
- **One harness fault, found by the second planner and worth carrying
  forward**: the gateway memoises expand-one answers, so a planner that asks
  about one chemical twice has its second request answered from Mongo and the
  expander never sees it. `asked` was therefore comparing the planner's asks
  against what survived a cache — fine for MCTS, which never repeats, and
  wrong for Retro*. The gateway's rule now applies on the comparison's side
  and `totals` claims the iteration count, which is the number a cache cannot
  hide. `docs/equivalence/retro_star.md` has the full account.
- Exit: a full tree search runs in a tab with no network after page load, and
  `tree_search_matches` confirms it against upstream over the same corpus.

**What end-to-end equivalence means, decided before the port rather than
after.** A tree search amplifies its inputs. `fast_filter` agrees with
upstream to 3.9e-6 and its nearest decision sits 5.3e-4 from the threshold,
which is comfortable for one call and not for thousands fed back into what
gets expanded next: a difference far below any tolerance can reorder two
expansions, and from there the trees diverge structurally and never
reconverge. So the claim is **`Routes` first, `Explored` second** — the same
finished pathways, judged before the same exploration. Routes are what a user
acts on; exploration order is an implementation detail that chaos will
eventually break, and demoting it keeps a true result from being reported as a
failure. The consequence for the port: routes have to be recorded in a
canonical, order-independent form as the search runs. `trees.py` already has
the five lenses (`Routes`, `Explored`, `Joins`, `Asked`, `Totals`), so a
divergence names which of them moved. Its `SCORE_TOLERANCE = 1e-9` is right
only for the table expander and will have to be revisited the moment a real
model drives the search.

**How much a search amplifies a rounding error, measured before the port
exists.** `expander.Jitter` moves the table's scores by the difference the
ports have been *measured* to have — 1e-4 for a model score
(`retro_template_relevance` against the service), 3.9e-6 for a plausibility
(`fast_filter`, run 33) — and `tree_search_matches` runs upstream a third
time with them moved. The arm is meaningful only because MCTS is
deterministic: `mcts_controller.py` imports `random` and its one use,
`random.shuffle(self.paths)`, is commented out, so the same expander answers
give the same tree. The bound must therefore be `max_iterations`, never the
30-second `expansion_time`, or the comparison is nondeterministic for a
trivial reason.

What the arm can say is narrower than it looks. MCTS's selection is
`rxn_score_from_model * est_value / visits + weight * sqrt(log(parent) /
visits)`, and `rxn_score_from_model` is `average_model_score` — so the retro
model's score is the only model number that steers the search, while
`plausibility` is stored on the node (lines 300, 554) and never enters the
arithmetic. The filter's influence on a tree is **membership**, not score: a
reaction it rejects never reaches MCTS. The arm measures the retro budget
faithfully and says nothing about the filter's, which is why `fast_filter`'s
claim is `passes` rather than a number. And `est_value` starts at 0.0, so
`q_sa` is zero until a terminal is found beneath a reaction — until then
selection is pure integer visit-count arithmetic, insensitive to any
perturbation at all, and the risk is concentrated in the later iterations.

**Run 35 is the worked example of how this measurement fails.** It was
launched with `buyables=leaves` against the priced `bkms` profile and
confirmed all five lenses on all three arms — over a search one expansion
deep. `is_terminal`'s `buyable()` is `bool(ppg) or smiles in
custom_buyables`, an **or**, so naming the table's leaves cannot stop a
seeded catalogue from terminating the precursors: salicylic acid was buyable
at $0.23 and the search was over before UCB ever chose between siblings. An
agreement computed over a set where no disagreement was possible is the
saturated-probe failure, and it confirms just as loudly as a real one.
`datasets.PROFILES` had already written the trap down; the parameters
ignored it. Both halves are now guarded —
`tree_search_matches._named_buyables` refuses the combination before the
stack is built, and `trees.terminated_by` reads the nodes rather than the
options, since it had reported `list` for a search the catalogue ended. The
deep case is `--param buyables=leaves --param profile=bkms_unpriced`.

#### What `expand_one` actually does, read at pin `9cb7a67`

686 lines in one controller, no data files.

**Most of it is dead on the search path, and that is checked against the
caller rather than assumed.** `mcts/api/expand_one_api.py` builds the request
itself, and sends `"return_reacting_atoms": False` **hardcoded**, with the
comment "Tree search always disables atom mapping / reacting-atom computation
regardless of `expand_one_options.return_reacting_atoms`". With
`mcts/options.py`'s defaults — `extract_template` False, `selectivity_check`
False, `cluster_precursors` False — four of the controller's blocks never run
on the search path:

| Block | Lines | Why it is dead |
|---|---|---|
| template extraction | 382–423 | `extract_template` and `selectivity_check` both false |
| reacting atoms, with the `_smilesAtomOutputOrder` remapping | 425–526 | `return_reacting_atoms` hardcoded false by the caller |
| selectivity check | 528–563 | `selectivity_check` false |
| clustering | 580–598 | `cluster_precursors` false |

That takes **`atom_map_rxnmapper` (an ALBERT transformer, ⏸) and `cluster`
off the critical path entirely** — they are reachable from the UI, not from
the search. Likewise `HIGHER_LEVEL_MODEL_NAMES` is `{"uspto_higher_level"}`,
which is not one of `template_relevance`'s five model names, so
`uses_higher_level` is always false here and the `abs_group` handler and
`pricer_smarts` are dead too. `retro_rerank_backend` arrives as `None`, gets
stripped from the payload by the API's own `if v is not None` filter, and so
takes the controller's default `"relevance_heuristic"`.

What is left live is: canonicalise, retro call per backend option with tie-
sharing ranks, dedup with the banned lists, fast_filter batch and the
threshold, per-fragment pricing, scscore/`rms_molwt`/`num_rings`, the
relevance-heuristic rerank, and the final key reshuffle. Every callee on that
list is already ported except the pricer.

**Two silent failures that mirror each other, and both end a search quietly.**
`PricerAPI` returns `0.0` for a connection error, for any other exception, and
for a genuine miss — all three indistinguishable — and `0.0` is what makes a
node non-buyable, so a pricer outage means no search ever terminates on price.
`fast_filter`'s outage substitutes `0.5` and so discards every precursor,
making every node a dead end. One failure gives infinite search, the other
gives none, and neither raises. The recordings have to distinguish both from
the legitimate result they imitate.

Fourteen things the port has to match that are not visible from the
endpoint's shape:

1. **Only the batch routes are live.** `FastFilterAPI` and `SCScorerAPI` are
   *commented out* in upstream's own source; only `FastFilterBatchAPI` and
   `SCScorerBatchAPI` are instantiated. So the batch-route figures on both
   models' pages are the ones that matter, confirmed from the caller rather
   than inferred from it.
2. **The threshold test is a rejection**: `if plausibility <
   fast_filter_threshold: continue`, so a score exactly on the threshold is
   **kept**. `>=`, not `>`. Three arms of the `fast_filter` comparison each
   spelled it out as `>` and so each discarded it; now one `plausibility.keeps`
   that every arm calls.
3. **A `fast_filter` outage silently empties a node.** If the batch call
   returns nothing, upstream substitutes `0.5` for every reaction — below the
   0.75 default — so every precursor is discarded and the node looks like a
   dead end rather than an error. The comment above it reads "something weird
   happening for fast_filter". A port that raised instead would be more
   sensible and less equivalent; the recording must be able to tell this apart
   from a node with genuinely no precursors.
4. **`zip(results, plausibilities)` truncates.** A short score list silently
   drops the tail of the results rather than failing.
5. **`average_model_score` is not an average.** It divides by
   `len(retro_backend_options)` — the number of *backends asked*, not the
   number of results that contributed — and duplicate outcomes `+=` into it.
   With one backend it is a sum, so an outcome two templates both reach scores
   strictly higher than either template alone. This feeds the rerank.
6. **The `necessary_reagent` term in the relevance heuristic is dead on the
   default path.** `_get_relevance` subtracts `4 * (necessary_reagent.count("[")
   / 2)^2`, read from `result["template"]["necessary_reagent"]` — but
   `result["template"]` is only set when `extract_template` or
   `selectivity_check` is on, and the lookup is wrapped in a bare
   `except (KeyError, TypeError)` that yields `""`. With upstream's defaults
   the term is always zero. Port the dead branch anyway, since the flags are
   reachable.
7. **`_get_relevance` divides by `average_model_score`**, so a zero or tiny
   model score produces an infinity or a very large magnitude rather than an
   error. All other terms are negative, so bigger-magnitude means worse.
8. **Ties are broken by insertion order.** `sorted(..., reverse=True)` is
   stable, so results with equal `precursor_score` keep dedup-dict order,
   which is retro-result order. `precursor_rank` therefore depends on
   dictionary insertion order; the port must preserve it or the ranks differ
   while every score agrees.
9. **Retro rank ties share a rank**: `current_rank` advances only when
   `normalized_model_score` changes, so equal scores get equal ranks and the
   sequence has gaps.
10. **Clustering truncates the result list.** With `cluster_precursors` on,
    `reranked_results[:max_num_for_clustering]` (default 100) is applied
    *after* reranking, so anything past 100 is dropped from what is returned,
    not merely left unclustered.
11. **Two different canonical forms share the name `cano_smiles`**: the first
    strips atom-map numbers (`canonicalize_smiles`), the second does not
    (`Chem.MolToSmiles(mol, isomericSmiles=True)`). They agree only for input
    with no atom maps.
12. **`banned_reactions` is checked against two spellings** of the same
    reaction, one using the raw input SMILES and one the canonical form; either
    match drops it. `banned_chemicals` is checked per fragment.
13. **Self-reactions are dropped**: `cano_outcome == cano_smiles` continues.
14. **The pricer is called with `canonicalize=False`** on already-canonical
    fragments, cached per fragment within a call, and `0.0` means not
    purchasable — which is also what makes a node terminal. Exact-match
    lookup; the DuckDB side has to agree exactly or the trees are a different
    shape rather than a different score.
15. **`fast_filter` is asked about the *raw* product, not the canonical one.**
    On the default path `processed_product = smiles`, the controller's
    unmodified argument, while the precursor side is canonical. So the reaction
    handed to the filter is `canonical_precursors>>raw_product`. The existing
    `fast_filter` runner fingerprints raw SMILES without canonicalising, which
    is why it matches — but it matches by coincidence of design rather than by
    construction, and the port must keep the asymmetry deliberately.
16. **`rms_molwt` is a root-mean-square over fragments of `ExactMolWt`** —
    monoisotopic, not average, mass; `num_rings` is `GetRingInfo().NumRings()`,
    the SSSR count. Both come straight from RDKit, so the WASM chemistry module
    already has them; neither is currently exposed by it.

### 6. UI, cache, telemetry

**Revised 2026-12-02, after the prior-art review of the amnesic pattern**
(`RESEARCH_PROMPT_AMNESIC.md` asks, `RESEARCH_PROMPT_AMNESIC_RESULT.md`
answers). What follows this block is the phase as first written; where the two
disagree, this block wins, and the stages below are the order of work.

What the review changed:

- **A service worker is required, not an extra.** Checked in upstream's
  frontend at our pin: every API call but three goes through the one `fetch`
  in `common/api.js`, and molecule images do not — `common/drawing.js` builds
  `/api/draw/?...` and the browser loads it by URL, in about ten places. A
  `fetch` patch alone is a UI with no structures. So: one dispatcher in the
  page, two ways in — the patched `fetch`, and a service worker that forwards
  URL-loaded requests to the tab that made them. The worker holds no state; a
  browser kills it after about thirty seconds.
- **A state file is downloaded and uploaded.** The file pickers are
  Chromium-only and OPFS persistence is unreliable across browsers, so OPFS is
  a cache between saves at most, and is not in the first build at all. The
  "cache lives in OPFS" decision in the table above waits on a measurement.
- **A change to state is a row operation from the first one**: upsert or
  delete, by primary key, with an operation id and a clock. Nothing consumes
  that yet. It is the one choice that keeps an overlay over immutable Parquet,
  a CRDT and a social-protocol store possible, and it costs nothing now.
- **The file says what it was made against**: format version, build, and per
  dataset a content hash and a schema version. Refuse on a schema mismatch
  rather than guess.
- **Decided to wait**: the CRDT library, ATproto (its private data went to
  public beta the day the review was written), the extension, a hosted mode,
  OPFS quotas.

**The recording is the bus.** The review's second recommendation is one call
bus that is both the trace and the replay log. It exists already: it is the
`Recording` each port replays, and the `Incomplete { missing }` a port answers
with when its recording is short. So a live search is a loop — run the search
over the recording, fetch the first missing answer from the live modules, add
it, run again — until nothing is missing. Three things follow:

- no verified code changes: what ran 14,812 comparisons against upstream is
  what runs in the tab;
- the state file, the debug panel and the cache are one object, and a saved
  recording replays with no model loaded, which is this phase's exit;
- a recording made by the live port is a table, so
  `nix/golden/search_in_process.py` runs upstream's planner over it on a
  laptop — agreement and amplification under a real model's scores, which is
  the gap phase 5 left open.

The cost is one re-run of the search per expansion. Expected to be nothing
beside a 120 ms expansion; **not measured**, and if it is wrong the fallback
is a resumable search, not a different design.

**Three decisions, 2026-12-02:**

- **The clone sits in an iframe inside our shell.** Upstream's layout owns the
  whole viewport, so a bar injected into it would be fought by it; an iframe
  keeps our chrome and CSS out of the clone entirely. The runtime lives in the
  shell, so both views still talk to the same objects ("Why one page with two
  views" stands). The price is mirroring the clone's URL into the address bar.
- **`amnesic/` is a directory here with a flake of its own**, as the crates
  are, under one rule: it imports nothing from ASKCOS. It holds the
  dispatcher, the service worker, the bus, the state-file codec, the storage
  adapters and the shell. Schemas, routes and services stay in `web/`.
  Publishing waits. ("Amnesic" is also Tails' word, for nearly the same
  thing.)
- **The first build ships `bkms_metabolic`**, because it is the one measured;
  `pistachio` is the first thing after it, by the same pipeline, because
  enzymatic chemistry alone is a weak demonstration.

**Stages**, each checked before the next:

| | Deliverable | Checked by |
|---|---|---|
| 1 | live `expand_one` under node: chemistry, template relevance, filter, scorer and pricer composed for the first time | upstream's service on the fermenter, over the expand_one corpus |
| 2 | a live search under node, by the loop above | upstream's planner over the port's own recording (laptop); routes as a set against upstream end to end (fermenter) |
| 3 | the runtime in a tab: workers, the submit-then-poll job runner, one dispatcher | the tab's state file replayed under node gives the same digest |
| 4 | upstream's frontend, patched at its one `fetch`, with the service worker for images | one target searched in the Tree Builder; an unported path answers "not in this build" |
| 5 | the shell: top bar, save and load, the debug panel over the recording, the capabilities panel | save, close the tab, load, replay with no model fetched |
| 6 | one static bundle on a LAN with the isolation headers | a second laptop, internet unplugged |

**Where the stages stand, 2026-12-05.** (`docs/blog-notes.md` keeps what was
learned on the way, in the order it was learned, for the write-up.)

- **Stage 1: done, with two findings** (`docs/equivalence/live_expand_one.md`,
  run 61). Every leaf inside its own bound; the same precursors for the 73
  molecules upstream's stack answered. Upstream's retro service failed on two
  molecules and reported them as dead ends; the port expanded both. And the
  order of precursors that tie exactly differs, on 39 of 75 molecules,
  because `rdchiral_cpp` returns one template's outcomes in hash-set order
  and the WASM build has a different hash. That one reaches a search: the
  planner expands children in rank order. Stage 2 removed the cause of both
  (upstream's deadlines, and the hash table); stage 1 has not been re-run
  since.
- **Stage 2: done, with one difference left and explained**
  (`docs/equivalence/live_search.md`, run 69). On x86 at upstream's pins,
  upstream's planners over the port's live expansions agree with the port's
  in 1,200 MCTS and 100 Retro\* searches. End to end against upstream's
  stack, 12 targets at four budgets: the same chemicals and reactions in 48
  of 48 searches, the same routes in 46. It took two changes to get there,
  both uniformity over tidiness: a second RDKit (2026.03.6) for the
  planners' questions, since upstream's planners and models are on different
  releases, and libstdc++'s hash table inside `rdchiral_cpp`, so one
  template's outcomes come back in upstream's order. What is left is one
  target at the 200-route cap, where two routes tie exactly in upstream's
  filter scores and differ by one float32 step in the port's.
- **Stage 3: done, nothing differing** (`docs/equivalence/tab_search.md`,
  run 71). Headless Chromium on the fermenter, the real catalogue, 12 targets
  at 30 iterations: every search has the same answer in the tab as under
  node, and the state file the tab saved (12 searches, 346 expansions)
  replays with the crates alone to the tab's digest. The page is asked in
  upstream's words, submit then poll. The tab took 97% of node's time; boot
  is 17 s cold on the VM and 5 s on a laptop. What it turned up for later
  stages: the state file is 3.7 MB a search at this budget, because it keeps
  every expansion's recording as text, so stage 5's save wants compression
  or a slimmer row; and the second RDKit is 2.0 MB beside the first's
  1.4 MB, of a 273 MB page that is 160 MB model. Retro\* ran in the tab on a
  laptop and was not in the fermenter run.
- **Stage 4: done; the fit is checked and agreement with upstream's gateway
  is not** (`docs/equivalence/frontend.md`, run 74). Upstream's frontend,
  built from source with five lines of its API client and three of its
  build config changed, ran One Step and a Tree Builder search in headless
  Chromium on the fermenter with nothing behind it: 58 precursor sets drawn,
  200 trees shown, an unported path answered 501 by name, and the saved
  state replaying to the page's digest. It needed more than the plan listed:
  the Tree Builder goes through a controller and a saved result and never
  calls the route stages 2 and 3 measured, and One Step looks up history,
  price and SCScore first. The routes written for it are compared with
  upstream's code and not with upstream's answers. Two things differ from
  the plan as written: the runtime boots inside the frontend's document, not
  in a shell around an iframe (stage 5 moves it), and a page reload forgets
  every result until stage 5's save and load.
- **Stage 5: done, nothing differing** (`docs/equivalence/session.md`, run
  77). The runtime moved into a shell at `/amnesic/` with upstream's
  frontend in an iframe and a second view holding Save, Load and what is
  loaded. A search made in one headless Chromium and saved was loaded into
  a second, started from nothing, which showed the same 200 trees to the
  same digest and never loaded the model: the runtime now loads in four
  parts, each when first needed, and the page is ready in 0.5 s where it
  took 15 s. Showing the saved result took 22 s against 432 s to search it.
  Not done: the debug panel is four read-only lists, the capabilities list
  is written by hand and not from upstream's 35 modules, the file is not
  compressed (7.1 MB a search), and a merge into a page with work of its
  own ran only by hand.
- **Stage 6: done by a driven browser; a person with a second laptop has
  not done it** (`docs/equivalence/lan.md`, commit `a06c2cd`). The site
  served over HTTPS with the isolation headers from the fermenter, opened
  from a laptop on the same network with no name resolving: secure,
  isolated, nothing asked of another host, a cold search in 59 s and a
  saved one shown in 4 s in a fresh browser, same digest. It found two
  things: the frontend fetched Roboto from Google (now in the bundle), and
  a first visit drew no structure until the service worker was in control
  (the shell now waits for it).
- **The loop is not free.** "Expected negligible" above was wrong. Rerunning
  the search from the start after every expansion is about a third of the
  time at 100 iterations and grows with the square of the budget. It also
  exposed a cubic `Tree::hops` in `search_graph`, since fixed (4.4 s to
  155 ms for one replay, content unchanged). Budgets much beyond the default
  will need the search to resume rather than replay.
- **Sensitivity is higher on real scores than on generated tables.** Moving
  scores by 1e-4 changed MCTS's routes at 2 of 120 budgets and its order at
  13, against none on the tables. The ports' measured error is 2.4e-5 on a
  model score.

**After the six stages** (ordered 2026-12-06; **reordered 2026-12-07**, see
"The order from 2026-12-07" below, which says where each of D, E and F
went). What the stages left open is folded into the step it belongs with, so
nothing is carried as a loose end.

| | Step | Carries with it |
|---|---|---|
| A (done, run 80, `docs/equivalence/routes.md`) | **The frontend's routes against upstream's gateway.** Stage 4's routes were written from upstream's code; ask upstream's gateway and the port the same things and compare, route by route | found: the fermenter's upstream has the historian seeded and answers real counts, so step D can be compared there. Left for later: upstream's asynchronous paths, which need Celery on the stack; the template's record beside a one-step precursor |
| B (compared and in the tab, runs 81 and 82, `docs/equivalence/pistachio.md`; open: the two items carried, a per-set score bound in the experiment, the frontend's handling of the guard's refusal) | **A second template set, `pistachio`**, by the pipeline `bkms_metabolic` went through | Retro\* in a tab on the fermenter (it has only run in a laptop's browser); the Retro\* raises upstream gave on 55 crossing searches |
| C (in progress: forgetting by part, the Datasets panel with its guard, the planner's starting settings, the debug recording, the session gzipped and the capabilities list made from upstream's 35 modules are in; run 90 confirmed the view's five claims, `docs/equivalence/view.md`; the dataset switch's licence tiers are not started) | **The rest of the amnesic view (6b)**: clear by part, the debug recording, the dataset switch, the planner's starting settings as a control | the session file's size (14 MB for one search over the real catalogue: compress it or slim the row); a merge into a page with work of its own, and a stale file, each run in a browser on the fermenter; the capabilities list made from upstream's modules and not by hand |
| D | **Fidelity of what is shown**: the historian's counts as Parquet, drawing ported properly | the frontend opened without the shell, at `/`, drawing nothing on a first visit: fix it there or send `/` to the shell |
| E | **Conference packaging (phase 7)** | a person, a second laptop and the cable out (the user's check); compression and a real web server; pages of the frontend beyond the planner asking another host for something; a returning visitor after a new build |
| F | **The rest of parity (phase 8)**, then **the split (phase 9)** | |

Belonging to the harness and not to a step: the signs `run_fetching` takes
for a failed fetch are a guess and get corrected as they are met; stage 1's
page still reports run 61 and wants one re-run.

#### The order from 2026-12-07

The goals changed ("Goals") and so did the order. There is a date on it: the
user is at MIT in a few weeks and means to show this to whoever runs
upstream, as a whole that works, matching a guest session there as closely
as it can, and then to ask which differences they would want. So a step is
judged by whether it removes a moment in that demonstration where the page
has to be excused.

Before the demonstration, in order:

| | Step | Done when |
|---|---|---|
| 1 | **Measure `reaxys` in a tab, and list every difference from a guest session at askcos.mit.edu.** The set is upstream's default and has never been fetched here. Its size decides whether the default experience fits an ordinary laptop, so it is measured before anything is built on it. The list is made side by side, in a browser, and is the to-do list for step 5 | **done, 2026-12-07.** The list is `docs/equivalence/guest.md`: sixteen differences, and the same chemistry underneath (175 of MIT's 176 precursors for paracetamol, scores equal). It moved one thing to the front of step 5 that was on nobody's list: the site serves a six-row catalogue unless given one, so every price is 0 and every ranking is in another order than MIT's. `reaxys` measured, on a laptop, before any comparison with upstream: 163,723 templates, a 218 MB archive, 258 MB to download once converted (a 201 MB graph and 57 MB of templates), and a page of 1.45 GB after one step of ibuprofen at 1,000 templates, against `bkms_metabolic`'s 1.14 GB by the same run and `pistachio`'s 4.41 GB. It ran with no change to the port: 181 precursors in 2.4 s, the set's fetch included. So the default fits an ordinary laptop and stays under the 2 GB guard. |
| 2 | **Port `reaxys`** by the pipeline `bkms_metabolic` and `pistachio` went through, and compare it with upstream on the fermenter | **done, 2026-12-08.** `docs/equivalence/reaxys.md`, runs 91 and 92 at `01d0e89`: every claim confirmed at the default bounds. One step, 977 precursor sets in the same order over 75 molecules, model scores within 1.7e-5; a search, the same chemicals, reactions and routes in 48 of 48, 2,603 routes. Nothing was changed in the port. Not done: a tab held to node with this set, and precedent counts (the seed profile has `bkms_metabolic`'s historian) |
| 3 | **The manifest, the chunked and checked fetch, and what is fetched kept by hash.** The app goes to GitHub Pages and the data to an object store. A first deploy with what exists, `pistachio` left out, comes at the start of this step and not the end: a site under a sub-path and a service worker there are where surprises are likeliest | **done, 2026-12-08, on the real hosts** (GitHub Pages from branch `pages`, folder `/docs`; an R2 bucket; `nix run .#deploy-data` and `.#deploy-app`): the three checks hold there, by hand with a headless browser, see "On the real hosts" in `docs/equivalence/hosted.md`. What follows is the stand-in that came first. `docs/equivalence/hosted.md`, run 93 at `3be7e5a`: a static server behaving as GitHub Pages does (a sub-path, no headers of ours, `404.html` for an unknown path) and a second origin for the data. The hosted page ran one step and a search; a second visit with the data's host stopped gave the same answers from origin storage and asked no other origin; an altered chunk was refused naming its host. `nix run .#host-site` writes the two directories to upload (101 MB of app, no file over 34 MB; 487 MB of data in 15 chunks, `pistachio` left out). The first deploy did not come at the start as written here: it needs a push and a bucket, which are the user's to make. Under a path the stand-in found faults that never showed at the root (the router's base, fonts and the icon asked of the host's root, the service worker's denylist), all fixed. Runs 94 to 97: the earlier browser experiments still confirm. Open: the real hosts; which sets may go in a public bucket |
| 4 | **The init screen and the profile link**: review, approve, progress with hosts and sizes, Run, and the way back. This is what step C's "licence tiers" became | a link reproducing upstream's guest defaults opens to a working planner; a bare visit opens with the open tier; unplugged after Run, a search still answers and the page has asked no host for anything. **Done on a stand-in and the fermenter, 2026-12-09** ([first_screen.md](docs/equivalence/first_screen.md), run 106, six claims; runs 102 to 105: the earlier browser experiments still confirm). "Asked no host" is shown by stopping both hosts, not by counting. On the real hosts the same day: a bare visit, the same browser again with no network, and the `reaxys` link, all answering. Open: a manifest named by a link, followed in a browser; modules are listed, not switchable |
| 5 | **Close the list from step 1.** Known already: upstream bounds a search by thirty seconds of wall clock, and this build by iterations (run by the clock and record the count reached, so the search still replays); upstream maps reacting atoms on every one-step expansion, with a mapper not ported here (`atom_map_rxnmapper`, an ALBERT transformer whose weights' terms are unchecked: the item likeliest to miss the date). Old step D's drawing fidelity and historian counts belong here, as far as the list says a guest would notice them | each line of the list is closed or stands in the page as a named difference. **Begun 2026-12-09**: lines 4 and 9 closed on the hosted site (the vendors' catalogues, a checkbox each on the first screen; prices as MIT's); 5 expected to follow and not looked at again. On the real hosts 2026-12-10: all six vendors, acetamide 0.2 and 4-aminophenol 1 a gram; by a link, Sigma-Aldrich alone. **Done 2026-12-10** but for the real hosts (`docs/equivalence/step5.md`): a search by the clock, kept as the count it reached (line 2); the order of precursors as MIT's (5); precedent counts, a checkbox a corpus (6); a molecule's abbreviations (13); the root goes to the shell (14). Reacting atoms (3) stood by decision until after the demonstration, the mapper being phase 8's; **ported 2026-12-12** at the user's asking (`docs/equivalence/atom_map_rxnmapper.md`), a module a visitor chooses, held to a recording and not yet to the running service. The rest of the list is said by the first screen and the amnesic view, or chosen |
| 6 | **Save to a folder and load from one; copy a link from the amnesic view** | a folder saved from one browser builds the same world in another with no network | **Done 2026-12-10**, run 124 (`docs/equivalence/step6.md`): 236 MB, a configuration and a session saved, and a fresh browser built from the folder with the data's host stopped, the same dataset hashes and answers. "No network" is no host asked for data: the application still comes from its host or the browser's cache. Saving is Chromium's; loading is any browser's. The browser's own folder dialog is not driven |

After it, and shaped by what is said there:

- An archival deposit as a source in the manifest, and WebTorrent as a kind
  of source if mirrors are not enough.
- Old step E, conference packaging (phase 7). Most of it is now a profile
  whose sources are the LAN host. What remains its own is a person with a
  second laptop and the cable out.
- Old step F, the rest of parity (phase 8) and the split (phase 9),
  unchanged.
- What old step B left open: `pistachio`'s two carried items. The set itself
  stays in the manifest, off unless asked for.

Not in the first build: the dataset terms switch, the OPFS cache, Retro\*'s
value network, the pathway ranker, clustering, hosting the model anywhere but
beside the page.

Decided 2026-12-05, for later and not for the first build:

- **The planner's starting settings become a control in the amnesic view.**
  Upstream does not count them as session state; in this port they behave
  like it, since the build's template set and iteration bound are what make
  a first search run at all. Until then they are seeded
  (`web/frontend/defaults.js`).
- **One user, and collaboration by file.** The page starts with its one
  user already logged in; the guest token is a placeholder and stays one.
  Working with somebody else happens out of band: one person plans, saves a
  session file and sends it; the other loads it and carries on, as the same
  one user. So nothing in a session file is anyone's in particular, and
  nothing in the page needs accounts. If more than one user is ever wanted,
  that is configured in the amnesic view too.
- **Drawing is to be ported properly, later**: upstream's abbreviations,
  fragment splitting, alignment, highlighting and annotation, in the
  gateway's chemistry module, checked against upstream's `/api/draw` on the
  fermenter. An exact match probably needs RDKit built with FreeType for
  WASM. What is there now is described in `docs/equivalence/frontend.md`.

- **The other datasets ship as Parquet too, eventually**, as the buyables
  do: the historian's reaction counts first among them, which is why the
  page answers zero for a chemical's history today.
- **Load merges, and a session is shared whole** (decided 2026-12-06). A
  loaded file is added to what the page holds, row by row. To share
  something small, start from a blank page, build it, and save that. Later
  the data model may be rethought so that part of a session can be split
  off and shared on its own.

Known and unsized: **drawing**. `nix/chem` exposes none, and upstream's
`/api/draw` is its own Python over RDKit. The plan is RDKit's SVG drawer
behind the same route, held to "looks right" and not to identity.

Two deliverables: the clone, and the control surface beside it ("The two
views"). The clone first, because the amnesic view's job is to manage state
that only exists once the clone can make some.

**6a. The askcos view (the clone)**

- Build the upstream frontend with one patch: its API client
  (`askcos_vue/src/common/api.js`) funnels every call through a single
  `fetch` in `API.request`; redirect that to the in-page adapter.
- Add a service worker route only for resources the browser loads by URL
  (for example structure images from `/api/draw/`). The frontend already
  registers a service worker through its PWA plugin, so extend that one
  rather than adding a second.
- Adapter surface: about 80 distinct `/api/` paths appear in the source.
  Needed first: token and user endpoints (guest only), `get-backend-status`,
  `status/celery/get`, `tree-search/*`, `legacy/celery/task/<id>/`,
  `results/*`, `banlist/`, `buyables/*`, `template/*`, `rdkit/*`, `draw/`.
  Unported paths return a clear "not available" response.
- Two-layer cache with lazy module instantiation, export and import.
- **The search's stopping rule has to be deterministic, or the replay is not a
  replay.** Upstream bounds a search by `expansion_time`, a wall clock
  defaulting to 30 seconds, so the same search on a faster machine runs more
  iterations and builds a bigger tree. A cached search whose stop point came
  from a clock cannot be replayed to the same tree — the rehearsal and the
  demo would differ, which defeats this phase's exit condition. So the tab
  bounds work deterministically: `max_iterations`, or a self-metered budget
  counting expansions or callee calls.

  WASM fuel is the obvious thought and is not available to us: fuel is an
  engine feature (Wasmtime's `consume_fuel`, Wasmer's metering middleware),
  not part of WebAssembly, and neither a browser nor node exposes anything
  like it. A counter in our own Rust is coarser and is deterministic, which is
  the property that matters here.

  This is a *product* requirement and not an equivalence one. Phase 5's
  comparison bounds both arms by `max_iterations`, upstream's own deterministic
  bound, because a port that stopped by a better rule would be answering a
  different question rather than the same question more tightly.
- Exit: a rehearsed search replays instantly after closing and reopening the
  tab, without loading any model.

**6b. The amnesic view (the control surface)**

- A top bar that switches views and nothing else, so the clone keeps looking
  like upstream.
- Session: save the current session to a file, load one back. This is also
  the first thing to ask a user for when something looks wrong, so the file
  has to be self-contained and say which datasets and which build it came
  from.
- Cache: save and load a cache file; clear by module, by job, or entirely.
  Per-part because the case that matters is one module's answers going stale
  after an upstream bump, with a rehearsed demo worth keeping around it.
- Debug recording: start and stop; records every module-to-module message
  and writes it out for offline analysis. Off by default — it holds
  everything the user typed. The format is the one
  `verify/askcos_verify/lenses.py` already reads, so a recording from a
  user's tab is replayable through the comparison that gates upstream bumps.
- Datasets: the enable/disable switch, in the three states that section
  describes — on by default, off behind accepting terms, or greyed out with a
  link about self-hosting. Enabling one fetches it by key from the host the
  page came from; disabling one must also drop what it put in the cache,
  because a cached answer computed from a dataset that is now off would
  otherwise outlive it.
- Telemetry view: cache hits, live runs, module loads, queue.
- Exit: with the Reaxys set disabled, a search runs and says what it could
  not use; after accepting the terms and enabling it, the same search returns
  upstream's default model's answers; disabling it again drops those results
  from the cache rather than leaving them to be served.

### 7. Conference packaging

**No longer what orders the work (2026-12-07).** The presenter's case is one
profile among others; see "The order from 2026-12-07".

- One static bundle; TLS for a LAN hostname; isolation headers; cache file
  served alongside; installable as a PWA.
- The dataset switch decides what the bundle carries and what it fetches: the
  `open` tier ships beside the page so a LAN demo with the internet unplugged
  works cold, and the tiers that need accepting terms are fetched from the
  host, which a disconnected laptop simply will not offer.
- Exit: a second laptop on the LAN, in Chrome, runs a cold search and a
  cached one with the internet unplugged.

### 8. The rest of parity

Everything the `retro` and `full` configs add, in rough order of difficulty.
Each lands as a greyed checkbox turning into a live one in the amnesic view,
and each gets its comparison before it gets its checkbox.

1. **Algorithms with no model**: `retro_exact_match`,
   `retro_template_enumeration`, `impurity_predictor`, and the remaining
   calculators. Cheapest, because there is nothing to convert.
2. **Small fingerprint networks**: `context_recommender` / `context_quarc`,
   `solubility` / `fastsolv`, `descriptors`. `context_recommender` is the
   first of these worth doing: it predicts reaction conditions, which is what
   turns a route into something a chemist can run. **Its v1 model is done,
   2026-12-11** (run 126): the frontend's Condition Recommendation tab
   answers. Its v2 models and QUARC are not.
3. **Graph networks**: `atom_map_wln`, `forward_wldn5` (**done,
   2026-12-11**, run 136: written in Rust from the SavedModels' graphs, not
   exported), `site_selectivity`,
   `general_selectivity`, `qm_descriptors`, and the chemprop-based modules.
   `atom_map_rxnmapper` joins them here, handed over by phase 4's read: it is
   an ALBERT transformer behind a pip package that fetches its own weights,
   and nothing on the near-term search path calls it — increment 5's searches
   run with it not started at all. Atom mapping is what makes a route
   displayable rather than findable, so it is wanted eventually and not now.
   **Ported 2026-12-12**, at the user's asking, as a converted graph and
   not a Rust network (`docs/equivalence/atom_map_rxnmapper.md`): one
   step's reacting atoms answer. Held to a recording of upstream's
   interpreters; not yet to the running service.
   Whether chemprop's message passing exports to a browser-runnable ONNX
   graph is unverified, and is the gate on this group.
4. **Similarity retrieval**: `retro_retrosim`, which needs the reaction
   corpus. A data decision as much as a code one — the corpus is the biggest
   thing we would have to host, and "Deferred" says why it waits.
5. **Sequence generators**: `retro_augmented_transformer`,
   `retro_graph2smiles`, the two forward transformers, and
   `ocsr_molscribe`. Beam search over the decoder session, with a KV cache
   managed as explicit graph inputs — see "Why beam search is the dividing
   line". Last on purpose, and a subproject rather than a step.

Unported modules stay reachable as remote calls until their comparison
passes, and appear in the amnesic view as unavailable rather than missing.

**The rule for each port from here, decided 2026-12-10.** After the order
from 2026-12-07 the work turns back to this list, and each module that lands
is one a visitor switches on or off when the page loads. MIT's back end keeps
every service up in case somebody asks; a tab has one user, so what is not
in use need not be held. Nothing unloads yet. Three things are kept true of
every port so that it can later, without a redesign:

1. **A worker of its own**, behind the rpc the runtime worker is behind
   (`amnesic/rpc.mjs`). A WASM memory grows and never shrinks, so the only
   way to give memory back is to end the worker that holds it. The catalogue
   is already so: DuckDB in its own worker, with a `close()` that ends it.
   The template sets are the exception: they load into the one runtime
   worker, and are freed only by a reload.
2. **Listed in the manifest as the data is** (a kind, its files by hash, its
   terms, what a page with it was measured at), and **named in the profile**
   as sets and catalogues are. The first screen's checkbox, the link and the
   refusal by name of what was not chosen then come with it, as they did for
   the vendors' catalogues.
3. **Nothing kept in the worker that the page cannot rebuild.** The session
   is the page's; what was approved is in the browser's store, so starting a
   worker again reads a disk and asks no host.

**Measured on the first port, 2026-12-11** (`context_recommender`'s v1
model, `docs/equivalence/context_recommender.md`): a second worker cost
its model and almost nothing else, 156.3 MB of WASM memory for 154.7 MB of
weights and 232 KB of code, because it holds no chemistry. A reaction's
fingerprints are made by the runtime's worker, which has RDKit, and handed
over as lists of bits. Started by the first request that needs it (104 ms
on a laptop, the weights read from the browser's store), ended from the
amnesic view, started again by the next request with no host asked. So the
rule holds for a module shaped like this one, and the shape to repeat is:
the model in its own worker, the chemistry asked of the worker that has it.

**Measured on the second, 2026-12-11** (`forward_wldn5`,
`docs/equivalence/forward_wldn5.md`), which is chemistry throughout and so
could not be split that way: it was given an RDKit of its own, in its own
worker, beside its networks. That cost 67 MB of memory (Emscripten's
initial 64 MB, not outgrown) and 1.2 MB of code, since only the part of
RDKit a module calls is linked into it; with 42 MB for the two models,
110 MB a worker. A request is answered in the worker from end to end. So a
module that needs chemistry carries its own, and the cost is a fixed
64 MB a worker and not a copy of the 20 MB library.

**Measured on the third, 2026-12-12** (`atom_map_rxnmapper`,
`docs/equivalence/atom_map_rxnmapper.md`), under node and in a headless
browser's tab: chemistry at both ends again, so an RDKit of its own, and the
first whose network is a converted graph, so an ONNX Runtime session of
its own too. 68 MB for the two WASM memories, of which 64 MB is
Emscripten's initial memory and 1.2 MB the tokenizer and mapping, for a
2.9 MB model; ONNX Runtime's own memory not measured. It is the case the
next paragraph asks about.

Still not decided: whether several small chemistry modules (the atom
mappers, the selectivity models) should share one worker by group, since
64 MB each is most of what they would cost.

What this port added to the rule's vocabulary: a dataset of kind `module`
in the manifest, a profile's `modules`, a first-screen row and a row under
Datasets in the amnesic view with Allow and Unload. A module not chosen is
refused by name with its size and terms. Its answers are not kept in a
session: a recording of a model's answer does not replay without the
model, and nothing asked for it.

Not started: unloading when idle, and moving the template sets out of the
runtime worker. The second is the one that would free the most.

### 9. Separating the framework from the rewrites

The step that makes this repo its final self ("What this repository is"):

- Each crate in `modules/` moves to its own repository, and the top-level
  flake's input changes from `path:./modules/<name>` to a URL. Nothing about
  how it is built, tested or compared changes.
- What stays: the goldens, the lenses, `nix/checks`, the fermenter flows, the
  build that assembles the site, and the ingest that turns reference data
  into Parquet.
- Exit: `nix flake check` on a clean checkout of this repo validates a set of
  modules it does not contain, and an upstream bump is a lock bump plus a
  comparison run.

## Sources of the facts below

Three kinds of evidence, kept separate:

**Measured in the build spike** (arm64 Mac, conda and pip, not Nix):

- All six working-set modules install natively on ARM with small substitutions
  (rdkit 2021.03.5 for 2020.09.5, `tensorflow-macos` 2.7.0, pure-Python
  rdchiral, PyPI torch 1.12.1, `libcxx<15`).
- scscore, fast filter, rxnmapper and template relevance served correct-looking
  answers; fast filter matched upstream's documented sample to seven digits.
- Native memory: template relevance about 680 MB with one template set, fast
  filter 288 MB, rxnmapper 135 MB, scscore 41 MB.
- Template relevance took 5 to 6 seconds per query with pure-Python rdchiral.
- Public template model archives are 125 to 764 MB each, about 2.2 GB total.
- Linux ARM was checked by package index only; expand-one and MCTS were
  import-tested only.

**Read from source** (`askcos2_core`, module repos, frontend):

- Seeded Mongo collections: chemicals 19.2 M documents, reactions 3.1 M,
  buyables 740 k, retro templates 433 k. Queries are key lookups, filtered
  searches and fingerprint similarity.
- Modules call each other through the gateway, confirmed for MCTS only.
- Celery tasks only wrap a `call_sync`; they add no compute.
- The frontend is public and MIT-licensed (Vue 3, Vuetify, Pinia, Vite). It
  polls `/api/legacy/celery/task/<id>/` every second with no client timeout,
  retries every two seconds on connection errors, sends a bearer token from
  local storage, and reads `get-backend-status` in the settings, retro,
  forward and status views.

**Reported by the prior-art review, not independently checked:**

- The official RDKit WASM build exposes reactions behind a compile flag that
  the default npm package may not enable; count fingerprints and per-atom
  reaction bookkeeping are thinner than in Python.
- No WASM port of rdchiral exists. `rdchiral_cpp` is MIT-licensed C++ and
  roughly ten times faster than the Python version.
- No browser-based retrosynthesis tool was found; this would be the first.
- ONNX Runtime Web is the mature inference option and is moving to a native
  WebGPU backend; execution providers must be listed explicitly or it falls
  back to CPU silently. (Phase 2c confirmed the CPU-WASM backend works and
  matches onnxruntime-python to 5.7e-06; WebGPU is still unexercised, and
  would need the jsep artifact, twice the size of the CPU one.)
- RDKit under Pyodide matched native output on 20,214 of 20,214 molecules.
- Licence terms and browser limits as given in the sections above.

One review claim was wrong: it said the frontend source is not public. It
cloned over https without credentials.

## Risks and open questions

| Risk | Why it matters | Resolved by |
|---|---|---|
| ~~RDKit reaction code plus `rdchiral_cpp` will not build or behave under Emscripten~~ | — | **Resolved in phase 1**: builds, and passes rdchiral's own tests |
| ~~RDKit version mismatch with upstream's pins~~ | — | **Measured in phase 1**: one artefact, 11 precursors in 2,500, absorbed by the comparator |
| ~~In-browser speed of template application~~ | — | **Measured in phase 1**: median 75 ms per molecule, 60x faster than the Python baseline |
| Licences of individual seed files and RXNMapper weights | Decides what the hosted page may serve without a user accepting terms | Partly measured 2026-11-29 (see Licensing): upstream publishes Pistachio and Reaxys records freely, so what remains is downstream terms, file by file, before phase 3 export. The three-state dataset switch means an unresolved file can ship as off-with-a-checkbox rather than blocking a release. RXNMapper's weights: MIT, read 2026-12-12 |
| Weights and seed data hosted on Dropbox | Links can change or die, breaking hash-pinned fetches | **Done for the seed data, 2026-11-29**: all twenty files are on the laptop's drive with recorded digests (`verify/askcos_verify/datasets.py`). Weights are already content-addressed through `nix/weights`. That protects this build and nobody else: the manifest with several sources, and a copy any user can keep, is the answer for everyone (2026-12-07) |
| `reaxys` is too heavy for an ordinary laptop's tab | It is upstream's default, so it is the default a newcomer is meant to get; `pistachio` takes 4.4 GB | **Measured 2026-12-07, and it is not**: 1.45 GB in a tab, 0.3 GB more than `bkms_metabolic`. Its graph is 201 MB to `pistachio`'s 908 MB, with three quarters as many templates. A machine with 8 GB has still not been tried |
| ~~The atom mapper is not ported~~ | — | **Ported 2026-12-12** (`docs/equivalence/atom_map_rxnmapper.md`). What remains: it is a module a visitor chooses, so a bare visit still starts with reacting atoms off; and it has not been compared with the running service |
| A data host that does not answer cross-origin requests, or a Pages site under a sub-path | Either stops the hosted page before any chemistry | Step 3 deploys first and builds second |
| Golden outputs need x86 Linux | An ARM-built reference is not quite upstream | The amd64 box as a Nix remote builder; needed only when golden outputs or weight conversions rebuild |
| Range-request chattiness | Many small requests per lookup would be slow even on a LAN | Phase 3 measurement; batch, sort, hold hot sets in memory |
| Similarity search without an index | Becomes a popcount scan over fingerprints written by hand | Phase 3; may stay remote |
| Frontend adapter surface is about 80 paths | More work than the handful first assumed | Phase 6; unported paths degrade clearly |
| Converting old-framework weights | PyTorch 1.12 and TensorFlow 2.7 exporters may not round-trip | Phase 4; run conversions on the amd64 box at upstream's pins |
| Browser memory | Working set near 1.1 GB natively; fine on laptops, not phones | One module measured in phase 2c: ~180 MB heap, 174 MB page of which 157 MB is one ONNX graph. Quantising the graphs is the obvious lever, and is unexplored |
| Download size per model | 157 MB for one template set; the published archives total about 2.2 GB | Phase 2c measured it. A conference demo over a LAN may want a quantised or pruned graph, and the cache from phase 6 |
| Port drift across 35 modules | Long tail may never be worth porting | Remote resolver keeps them usable |
| ~~RDKit version changes the model's input, not just its output~~ | — | **Resolved in phase 2b**: upstream's pins build under Emscripten and the divergence is 0/76. The allowance stays in the comparator, because a future bump brings it back |
| A later RDKit is wanted for something else — a fix, a platform, a 2026 release | Taking it costs the exact fingerprint again, now that exactness has been had | Keep the version a variant and decide with the comparator's own numbers, not by preference |
| The reference recording is made on ARM, where upstream's `rdchiral_cpp` pin cannot be installed | A template-application difference cannot be attributed with confidence | Phase 2 established the limit; resolved only by the x86 golden work |
| A comparator allowance hides a real bug | Each artefact class set aside is a place a regression could pass | `negative-<module>` must reject a perturbation aimed at every branch, including each allowance |

Not yet researched or measured: seeded data size on disk and as Parquet;
browser inference speed; cold-start time per module; alternatives to DuckDB
for key lookups (SQLite over HTTP ranges, Lance, hash-sharded files); Nix
packaging routes for the old Python stacks; upstream issues about ARM or
lightweight deployment.

Phase 1 measured speed under node, not in a browser, and the model itself was
run with ONNX Runtime for Python rather than in the page. Both are phase 4
work; neither affects the go decision, since the chemistry was the expensive
part and the network is one feed-forward pass.
