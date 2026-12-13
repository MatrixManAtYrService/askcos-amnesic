# askcos_amnesic

ASKCOS v2 in a browser tab. The design and the remaining phases are in
[PLAN.md](PLAN.md); this file is what exists and how to run it.

Built so far: phase 0 (the upstream working set running natively), phase 1
(the chemistry module in WASM, template relevance ported), phase 2 (the
equivalence harness), phase 2b (RDKit at upstream's own pin for WASM, which
removed the version artefacts phases 1 and 2 had to allow for), phase 2c
(one retro step running in an actual browser tab) and phase 4 (`scscore` and
`fast_filter`, the two leaf models the search actually calls, both ported
whole and both confirmed against the running service). Phase 3 and phase 5
onwards are not started.

## What is in the tab, and why to believe it

Every component of upstream ASKCOS (`askcos2-core` at c768e56, and the module
repositories it names), with what stands in for it in the browser and how far
that stand-in has been checked against the original. The last column is the
measured agreement where there is one; it links to a page saying what was
compared, over what, and what was set aside. A dash means nothing has been
measured, so nothing is claimed.

This table is also the to-do list: a row changes when its comparison passes,
not when its code is written. [PLAN.md](PLAN.md) has the order of work, and
[docs/equivalence/](docs/equivalence/README.md) says what a page has to
contain before a number may appear here.

**How** a component gets into the tab:

- **ported**: rewritten by us in Rust and compiled to WASM
- **compiled**: upstream's own dependency, same source, built for WASM
- **converted**: upstream's weights turned into ONNX by the build, never
  hand-ported, and run by an external runtime
- **external**: an existing browser-capable project does the job
- **upstream's own**: used as shipped

**Status**: ✅ confirmed against the running upstream service · ◑ built, and
checked only against a recording or a transcription of upstream · ☐ not
started · ⏸ deferred, with the reason in PLAN.md

### What everything else stands on

| Upstream | In the tab | How | Status | Agreement with upstream |
|---|---|---|---|---|
| RDKit 2020.09.5 in the model services, 2026.3.6 in the planners | the same RDKit under Emscripten (`nix/chem`), one module for each | compiled | ✅ | [fingerprints and canonical SMILES identical, 76/76](docs/equivalence/chemistry.md); [the planners' module spells 13,630 molecules as upstream's planner does](docs/equivalence/live_search.md) |
| `rdchiral_cpp` 1.1.2 (template application) | the same C++ under Emscripten, in the same module | compiled | ✅ | [rdchiral's 43 cases pass; precursors identical, 76/76](docs/equivalence/chemistry.md); [one template's outcomes in upstream's order, by libstdc++'s hash table](docs/equivalence/live_search.md) |
| PyTorch 1.12 under TorchServe | ONNX Runtime Web over a converted graph | converted + external | ✅ for template relevance | [logits within 6.3e-5 of PyTorch; browser within 5.7e-6 of that](docs/equivalence/inference.md) |
| TensorFlow 2.7 (`fast_filter`) | a Rust port in WASM; `tf2onnx` was abandoned, see the page | ported | ✅ | [the model it served now runs with no TensorFlow and no ONNX in the tab](docs/equivalence/fast_filter.md) |
| MongoDB, seeded with reference data | DuckDB-WASM over static Parquet, pinned in `nix/duckdb` | external | ✅ for the buyables | [a tab reading the buyables as Parquet answers as the running service does, and the file holds what the collection holds row for row, 739,719 rows](docs/equivalence/pricer.md) — the other collections are not converted yet (775,812 documents seeded) |
| Celery, RabbitMQ, Redis | an in-page job runner speaking the same submit-then-poll protocol | ported | ☐ | — |
| The FastAPI gateway (`askcos2_core`) | an in-page adapter answering `/api/*` | ported | ☐ | — |
| The Vue frontend (`askcos-vue-nginx`) | built from source with a one-line API patch, and a footer that names this build | upstream's own | ☐ | — |

### The near-term target: the 15 modules of `retro_minimal`

| Upstream module | What it is | How | Status | Agreement with upstream |
|---|---|---|---|---|
| `retro_template_relevance` | one-step retro: a template classifier, then template application | ported (handler) + converted (network) | ✅ `bkms_metabolic`, `reaxys`; `pistachio` with a wider bound | [same templates, ranks and precursors, 76/76; scores within 1e-4; 1 template at the probability cut set aside](docs/equivalence/retro_template_relevance.md). [`pistachio`](docs/equivalence/pistachio.md): scores within 5.2e-4, which moves the cut; 4.4 GB in a tab, allowed by its user first. [`reaxys`](docs/equivalence/reaxys.md): scores within 1.7e-5, the same precursors and routes throughout; not in the default bundle (CC BY-NC) |
| `scscore` | synthetic complexity, 1 to 5 | ported, whole model | ✅ | [scores within 5.2e-7 of the service, 76/76, same molecules parsed; upstream's own two routes differ by 4.3e-7, so equality was never on offer](docs/equivalence/scscore.md) |
| `fast_filter` | plausibility classifier for a proposed step | ported, whole model | ✅ | [every one of 287 reactions kept or discarded alike; scores within 3.9e-6; nearest decision 5.3e-4 from the threshold](docs/equivalence/fast_filter.md) |
| `context_recommender` (v1) | reaction conditions for a reaction: what the frontend's Condition Recommendation tab asks | ported, whole model and the search around it; a module chosen on the first screen, in a worker of its own | ✅ the v1 model | [310 reactions, eighteen conditions each, the same names in the same order as the service; scores within 3.3e-5](docs/equivalence/context_recommender.md) |
| `forward_wldn5` | the product of a reaction, from its reactants: what the frontend's Product Prediction tab and "Predict with conditions" ask | ported, both networks, the search between them and the chemistry either side; a module chosen on the first screen, in a worker of its own with an RDKit of its own | ✅ both trained models | [646 requests: the same first product in every one, the same list throughout in 630, under 1e-3 of the probability moved in all but one, which is a tie at a cut and measured as one](docs/equivalence/forward_wldn5.md) |
| `tree_search_expand_one` | one expansion: retro model, filter, scoring, pricing | ported | ✅ `bkms_metabolic` only | [the same precursors in the same order, 2,025 outcomes over 75 molecules, with the same properties and ranks; scores within 4.4e-16 relative; the models' answers replayed from upstream so the orchestration is all that is compared](docs/equivalence/expand_one.md). [Run live on its own chemistry, models and catalogue](docs/equivalence/live_expand_one.md): the same precursors for the 73 molecules upstream's stack answered, every leaf inside its bound; exact ties came out in a different order then, [since matched](docs/equivalence/live_search.md) |
| `tree_search_mcts` | the tree builder | ported | ✅ `bkms_metabolic` only | [the same graph, steps, iterations, questions and routes as upstream's own search, over a list and over the catalogue; no score difference at all; both arms over one recording of upstream's callees. Over 100 generated tables at every budget, 6,533 searches, none differing (laptop)](docs/equivalence/tree_search.md). [Live against upstream's whole stack on x86](docs/equivalence/live_search.md): the same chemicals and reactions in 48 of 48 searches, the same routes in 46, the other two at the 200-route cap; upstream's planner over the port's expansions agrees in 1,200 of 1,200 |
| `tree_search_retro_star` | the Retro\* planner | ported | ✅ over the fixed expander | [the same graph, steps, questions and four routes as upstream's own planner over five iterations; no score difference at all; the value network refused rather than stood in for. Over 33 generated tables at every budget, 8,279 searches, none differing (laptop)](docs/equivalence/retro_star.md). [Upstream's planner over the port's live expansions on x86](docs/equivalence/live_search.md) agrees in 100 of 100; not yet put to upstream's stack end to end |
| `value_network` | guidance for Retro\* | converted | ☐ | — |
| `pathway_ranker` | Tree-LSTM ranking of finished routes | converted + ported | ☐ | — |
| `cluster` | groups results: k-means, HDBSCAN, by reaction class | ported | ☐ | — |
| `count_analogs` | analog counting by graph enumeration | ported | ☐ | — |
| `pmi_calculator` | process mass intensity | ported | ☐ | — |
| `molecular_complexity` | complexity measures; off by default in the search | ported | ☐ | — |
| `reaction_classification` | reaction class, Pistachio-trained | converted | ☐ | — |
| `atom_map_rxnmapper` | the atoms that change in each precursor of one step, which upstream's frontend asks of every one: IBM RXNMapper, an ALBERT transformer | converted (the network) + ported (the tokenizer, the mapping, the chemistry either side); a module chosen on the first screen, in a worker of its own | ◑ | [287 reactions: the same question to the network, the same mapping, the same mapped reaction and the same reacting atoms in every one, confidence within 2.7e-6; against a recording of upstream's own interpreters on a laptop, not yet the running service](docs/equivalence/atom_map_rxnmapper.md) |
| `ocsr_molscribe` | image to structure | converted, with a decoding loop | ⏸ | — |

### What the gateway does itself

Not modules: code in `askcos2_core` that the frontend and the search call
directly. Most of it is lookups over the seeded Mongo.

| Upstream | What it is | How | Status | Agreement with upstream |
|---|---|---|---|---|
| `buyables`, `pricer` | the catalogue, and the price lookup that ends a search | ported, in a tab | ✅ | [a headless browser tab matches the running service: 250/250 decisions, 200/200 prices exactly, over a 5.42 MB Parquet it fetched over HTTP and counted 739,719 rows in — the rows the collection holds](docs/equivalence/pricer.md). The engine runs in a worker and the parquet extension is served by the page, so nothing reaches extensions.duckdb.org |
| `historian` | how often a chemical appears in the corpora | ported, in a tab: a file a corpus, a checkbox each | ✅ | [the route answers as upstream's gateway does over BKMS's counts, and Reaxys's give the counts MIT shows](docs/equivalence/step5.md) |
| `template` | template lookup by id | ported, over the reference data | ☐ | — |
| `reactions` | literature precedents from the reaction corpora | — | ⏸ | — |
| `banned_chemicals`, `banned_reactions` | per-user exclusion lists | ported, held in memory | ☐ | — |
| `tree_search_results` | saved searches | ported, held in memory | ☐ | — |
| `rdkit` | canonicalise, validate and convert, as endpoints | ported, over the chemistry module | ☐ | — |
| `draw` | structure, reaction and template images | ported, over the chemistry module | ☐ | — |
| retro, forward, atom-map and selectivity controllers | dispatch to whichever backend is asked for | ported | ☐ | — |
| `tree_analysis` | runs the ranker, classifier, PMI and analog counter over a finished tree | ported | ☐ | — |
| `tree_search/multi_target`, `tree_optimizer` | multi-target MCTS; route selection by integer programming | not yet planned | ☐ | — |
| `user`, OAuth, API logging, the chatbot proxy | accounts and server-side services | none: guest only, by design | n/a | n/a |

### The rest of parity

What upstream's `retro` and `full` configs add. None is started, and each
stays reachable as a remote call to a real upstream service until its
comparison passes.

| Upstream module | Config | What it needs | Status |
|---|---|---|---|
| `retro_exact_match`, `retro_template_enumeration` | `retro` | algorithm, no model | ☐ |
| `atom_map_indigo` | `retro` | the Indigo toolkit, which would be a second chemistry library in the tab | ☐ |
| `atom_map_wln` | `retro` | a graph network | ☐ |
| `retro_retrosim` | `retro` | similarity search over the whole reaction corpus | ⏸ |
| `retro_augmented_transformer`, `retro_graph2smiles` | `retro` | sequence decoding with beam search | ⏸ |
| `impurity_predictor` | `full` | algorithm over the forward predictors | ☐ |
| `context_recommender`'s v2 models, `context_quarc` | `full` | fingerprint and graph networks | ☐ |
| `solubility`, `fastsolv`, `solubility_fusion_cycle`, `descriptors` | `full` | small networks | ☐ |
| `site_selectivity`, `general_selectivity`, `qm_descriptors` | `full` | graph networks; whether they export to ONNX is unverified | ☐ |
| `forward_augmented_transformer`, `forward_graph2smiles` | `full` | sequence decoding with beam search | ⏸ |

## Run the upstream working set

```
nix run .#upstream-stack      # six modules, the gateway and Mongo
nix run .#upstream-smoke      # one request per service
```

The first run resolves a conda environment per module into
`$XDG_STATE_HOME/askcos2_amnesic` (override with `ASKCOS_AMNESIC_STATE`), which
takes some minutes and several gigabytes; later runs reuse them. Each module's
environment is transcribed from its own `Dockerfile_cpu` in
[`nix/upstream/modules.nix`](nix/upstream/modules.nix). The process list, logs
and restarts are process-compose's, on port 8089:

```
nix run .#upstream-stack -- process list
nix run .#upstream-stack -- process restart gateway
```

On x86_64-linux the modules get upstream's pins exactly. On other platforms
they get the substitutions the build spike found (`rdkit` 2021.03.5 for
2020.09.5, `tensorflow-macos`, pure-Python `rdchiral`, `libcxx<15`), so the
stack runs but is **not** the reference for equivalence; phase 2 builds that on
x86_64-linux.

That x86_64 reference is the one piece that needs a machine other than a
laptop, and [docs/fermenter.md](docs/fermenter.md) says how to use one, and
[verify/README.md](verify/README.md) is the record of how far it has got: the upstream stack and this one stood up side by side on a
Linux box under
[ferment](https://github.com/MatrixManAtYrService/ferment), walked through the
same trial, and compared. It is the **verification flow** — what to run when an
upstream version moves — and it lives apart, in `verify/`, with a flake of its
own. Nothing in this section or the next needs it.

Mongo starts empty. Everything except buyable lookups works without seeding,
so MCTS runs but finds no buyable route.

## Build the browser pieces

```
nix build .#chem                      # RDKit + rdchiral_cpp, one WASM module
nix build .#chem-2020_09_5            # the same, at a different RDKit
nix build .#modules-wasm              # the ported modules, wasm-bindgen
nix build .#template-relevance-bkms   # weights as ONNX, plus templates.jsonl
nix flake check                       # the above, with their own tests
```

`nix build .#chem` runs rdchiral's own 43 test cases against the WASM build
(three times each, to catch state leaking between runs), plus checks on
canonical SMILES, fingerprints and error handling.
`.#template-relevance-bkms` compares its exported graph against PyTorch before
it will install.

RDKit's version is a variant, because it decides whether the candidate's model
input can match upstream's at all. `chem` is built at the version the committed
recording was made with (2021.03.5); `chem-2020_09_5` is upstream's own pin and
`chem-2025_03_6` is what nixpkgs carries. All three pass rdchiral's tests; the
first two agree with upstream's fingerprints exactly and the third does not.
See settled decision 2 in [PLAN.md](PLAN.md) for the measurements.

## Run it in a browser

```
nix run .#browser-page              # serves the page at http://127.0.0.1:8099/
```

The page loads the chemistry module, the ported module and ONNX Runtime Web,
and answers a molecule with the host serving files and nothing else. It also
runs the whole corpus and posts a digest of its answers back to the server, so
the tab can be compared with node:

```
nix run .#digest-templ-rel -- <logits.json> node.json   # the same run, under node
nix run .#diff-digest -- browser-digest.json node.json  # the two, compared
```

The two share `nix/browser/pipeline.mjs` and differ in one thing: the page
computes its logits with ONNX Runtime Web, node takes them from the file
onnxruntime-python wrote. So the comparison is of the two inference backends
over the same graph, and nothing else. All 76 molecules give the same answer.

### Upstream's frontend, with no server

```
nix run .#amnesic-site              # http://127.0.0.1:8096/ (which goes to /amnesic/), over the fixture catalogue
nix run .#amnesic-site -- 8096 buyables-slim.parquet
```

Upstream's own frontend, built from its source at the flake's pin with its
API client's `fetch` pointed at the page. The planner's One Step and Build
Tree work, results are listed and open in the Tree Explorer, and anything
this build does not answer says "not in this build". A reload forgets
everything unless it was saved, below.
[What each route answers](docs/equivalence/frontend.md).

### The shell: save a session, load it later

The same site at `http://127.0.0.1:8096/amnesic/` puts the frontend under a
bar with a second view. **Save session** downloads one file holding every
search and expansion made; **Load session** adds a file's contents to the
page. A loaded result opens in the Tree Explorer by replaying its recording,
and the model is not fetched for that. To hand work to someone else, send
them the file. To share something small, start from a blank page, build it,
and save that. [How it was checked](docs/equivalence/session.md).

### On a network, with no internet

```
nix run .#lan-cert -- certs <address>       # an authority and a certificate, in ./certs
nix run .#lan-serve -- certs 8443 [catalogue.parquet]
nix run .#bundle -- site [catalogue.parquet]   # or: plain files, for another host
```

### On two static hosts

```
nix run .#host-site -- ./app ./data /askcos-amnesic/ https://data.example/
nix run .#browser-hosted -- answers.json    # the same, served locally and visited four times
```

To deploy to a bucket and a repository of your own:

```
export S3_ENDPOINT=https://<account id>.r2.cloudflarestorage.com
export AWS_ACCESS_KEY_ID=… AWS_SECRET_ACCESS_KEY=…     # an R2 API token, Object Read & Write
nix run .#deploy-data -- <bucket> https://<the bucket's public address>/ https://<you>.github.io
nix run .#deploy-app -- https://<the bucket's public address>/ /<repository>/
git push --force <remote> pages
```

`deploy-data` copies the chunks by the S3 interface (R2 unless
`RCLONE_S3_PROVIDER` names another), sends nothing the bucket already has,
compares what is there with what was sent, and then fetches one chunk
from the public address as a page on the app's origin would: it says so if
the bucket is not public or lacks the CORS policy, and prints the policy.
`deploy-app` writes the app as one parentless commit on a branch `pages`,
under `docs/`, and pushes nothing; Pages is then set, once, to deploy from
that branch and the folder `/docs`. The branch is its own so that a
redeploy replaces 100 MB and does not add it to `main`, whose `docs/`
holds the write-ups.

A visit starts at a screen that says what would be fetched, from where
and on what terms, and fetches nothing until it is approved; after Run the
page asks no host for anything. A link can carry a configuration:
`…/amnesic/#profile=…`, copied from the amnesic view. [How it was
checked](docs/equivalence/first_screen.md).

`./app` goes to a host that serves files under a path and sets no headers
(GitHub Pages); `./data` is `chunks/<sha256>` and goes anywhere that
answers a GET from another origin. The app's `manifest.json` names the data
address; every chunk is hashed before it is used and kept in the browser
afterwards. `pistachio` is left out. [How it was
checked](docs/equivalence/hosted.md); it has not been put on the real hosts.

Another machine opens `https://<address>:8443/amnesic/`. It has to trust
`certs/ca.pem` first: without HTTPS a browser gives a page from another
machine no service worker, and no structure is drawn. Nothing is fetched
from anywhere but that address.
[What a host has to do, and how it was checked](docs/equivalence/lan.md).

### A search in the tab

```
nix run .#browser-runtime -- answers.json [catalogue.parquet] [cases.jsonl]
nix run .#state-replay -- answers.json.state.json report.json
```

The first serves the runtime page, drives it in headless chromium through
the searches in `cases.jsonl` (upstream's own request bodies, submitted and
then polled as upstream's frontend does) and keeps what the page answered
and the state file it would save. The second replays that file with the
ported crates alone: no model, no catalogue, no chemistry.
[On the fermenter](docs/equivalence/tab_search.md) the tab and node gave the
same answer in 12 of 12 searches, and the file replayed to the tab's digest.

## Check a module against upstream

`nix flake check` runs everything that can run in a sandbox, which is
everything except making a recording:

```
compare-templ-rel    the candidate against the recorded upstream answers
negative-templ-rel   that the comparator rejects deliberate breakage
schema-templ-rel     the written contract against upstream's source
chem, modules, modules-wasm, template-relevance-onnx
```

Recording needs the upstream stack up, because it asks the real service and
the real RDKit:

```
nix run .#golden-templ-rel           # into golden/, then commit it
```

It happens in two halves. First the service's answers over HTTP. Then what
upstream's *own* RDKit made of the corpus — canonical SMILES and fingerprint
bits — taken from inside the module's environment:

```
nix run .#upstream-python-template_relevance -- <a script>   # upstream's own interpreter
```

The second half is what lets the comparison tell "the model saw a different
input vector" apart from "the port ranks differently". Without it, a
fingerprint difference between RDKit versions looks like a porting bug — and
now that the candidate runs the recording's own RDKit, it is what turns the
same comparison into a direct test of the WASM build: the same version, native
and under Emscripten, must produce the same fingerprint, so a difference is a
failure rather than a note.

Then, needing nothing running:

```
nix run .#compare-templ-rel          # candidate vs the recording
nix run .#negative-templ-rel         # that the comparator has teeth
nix run .#schema-templ-rel           # contract vs upstream's source
nix run .#bench-templ-rel            # candidate speed
nix run .#diff-golden -- <old> <new> # upstream's behaviour, before vs after a bump
```

The recording is committed; the logits are not, since the comparison recomputes
them each time — first asking the WASM chemistry module what the network is
fed, then running the pinned ONNX graph over exactly that. The fingerprint is
the candidate's own, because in a browser there is no other RDKit; the harness
has none either.

Adding a module is one entry in `ported` in
[`nix/checks/default.nix`](nix/checks/default.nix); the five commands and
three checks follow from it.

## What the comparison found

For the 76-molecule corpus in `corpus/template_relevance.txt`, against
upstream's `bkms_metabolic` model: **all 76 molecules match**. Where the two
sides' model inputs agree, that means the same templates in the same order,
the same precursors per template, and scores within 1e-4 — the ONNX
conversion's own measured logit difference is 6.3e-5.

Every molecule is compared in full, and exactly one difference is set aside:

- **1 template** at the cumulative-probability cut, where upstream's sum
  reaches 0.999 one position later than the candidate's — a margin of 5.3e-8,
  which is the ONNX conversion's rounding rather than a porting mistake.

That is what moving to upstream's own RDKit bought. At RDKit 2025.03.6 the
same comparison also passed, but with two further allowances: 20 precursors of
roughly 7,000 that the newer RDKit refuses to parse (upstream's writes
hypervalent phosphorus such as `CCO[PH](=O)(=O)O`; 2025 rejects it as "Explicit
valence for atom P, 7, is greater than permitted"), and 4 molecules of 76 whose
chirality-aware Morgan fingerprint differed although the canonical SMILES
agreed — isotopes and multiple stereocentres. For those four the network was
fed a different vector, so the ranking was not comparable at all and only the
chemistry could be checked. Both allowances are now 0, and the comparator still
has them, because a bump to a newer RDKit would bring them back.

The header of
[`nix/checks/compare_templ_rel.mjs`](nix/checks/compare_templ_rel.mjs) states
what is compared at each stage, what is set aside, and why.

The schema check finds no drift between
[`interfaces/retro_template_relevance.json`](interfaces/retro_template_relevance.json)
and upstream at the current pins. It records one difference worth knowing: the
gateway defaults `maxCumProb` to 0.995 while the serving handler defaults it to
0.999, and since the gateway always sends every field, a request through the
gateway uses 0.995.

Speed, on an M-series laptop under node, excluding inference: median 75 ms per
molecule, mean 135 ms, max 485 ms, over the same corpus. The spike measured 5
to 6 seconds per query for the same work with pure-Python rdchiral.

In a tab, on the same corpus and machine: median 121 ms, max 1.36 s, about
180 MB of JS heap, and a 174 MB page of which the ONNX graph is 157 MB. The
browser is not slower than node, and inference is not the cost — template
application is, as it is natively. ONNX Runtime Web and onnxruntime-python
agree to 5.7e-06 over 7,984 logits, enough to shift one template's rank number
by one position for one molecule without changing any answer; PLAN.md phase 2c
explains why that is reported rather than failed.

Moving to upstream's RDKit cost nothing in speed; if anything it gained.
Measured back to back on a busy machine, the pinned 2021.03.5 ran the corpus at
a median of 132 ms against 2025.03.6's 146 ms, both repeated. Those absolute
figures are about twice the ones above, measured on the same corpus with the
same code on a quiet machine, so compare the two versions with each other and
not with the paragraph above.

`negative-templ-rel` perturbs the recording seven ways — a dropped precursor, a
changed precursor, two templates holding each other's rank, a score past
tolerance, a precursor the candidate's chemistry cannot reach, a moved bit in
upstream's recorded fingerprint, and a recording with upstream's inputs missing
— and fails unless the comparator rejects each one and accepts the unperturbed
recording. It aims each perturbation at the branch it tests, choosing its
targets from a dry run; where the current configuration leaves a branch
unreachable, it manufactures the case, claiming a recording from another RDKit
so the "ranking not comparable" path runs anyway. That it passes is the reason
to believe the match above means something: every allowance is an opportunity
for a comparator to swallow a real bug.

A deliberately broken module is caught from more than one direction. Removing
the module's "no transformation happened" check fails its unit tests before any
comparison runs. Changing a default the unit tests do not pin — `max_cum_prob`
from 0.999 to 0.99 — passes them, and is caught by both the comparison
(13 templates applied instead of 25 for one molecule) and the schema check.

## Layout

```
flake.nix            upstream repos and rdchiral_cpp as pinned inputs
nix/upstream/        native upstream stack under process-compose
nix/weights/         hash-pinned .mar fetches, converted to ONNX
nix/chem/            Emscripten build of RDKit + rdchiral_cpp, and its tests
nix/modules/         Rust crates, native and wasm-bindgen
nix/golden/          recording upstream's answers and inputs; merging; diffing
nix/checks/          comparators, negative tests, schema check, benchmarks
nix/browser/         the page, its static server, and the browser-vs-node digest
verify/              the verification flow: both stacks on a Linux box, compared
modules/             one Rust crate per ported module
interfaces/          the written contract per module
docs/equivalence/    one page per component: why we think it matches upstream
corpus/              test inputs
golden/              recorded upstream answers, committed
```

## Notes for later

- The chemistry module is built without PNG metadata support: RDKit needs zlib
  for it, and Emscripten's zlib is a download the build sandbox cannot make.
  Nothing in the retro working set uses it.
- At upstream's RDKit pins the WASM build also leaves out `MolDraw2DJS` and
  `DrawTextJS`. They include embind's headers, which need C++17, while RDKit of
  that era asks for C++11 and uses `std::binary_function`, which C++17 removed.
  Only RDKit's own MinimalLib uses those backends and nothing here draws
  molecules. `nix/chem/default.nix` says this where it does it.
- `modules-wasm` is built for the web and fetches its `.wasm` by URL, so under
  node the bytes have to be passed in; both harness scripts do that.
- The recording is made on this machine, where upstream's `rdchiral_cpp` pin
  cannot be installed: conda-forge has it for osx-arm64 only at 1.1.5, needing
  Python 3.11+ and RDKit 2026.09, while upstream pins Python 3.8 and RDKit
  2020.09.5. linux-64 has the matching builds. So the native stack here uses
  pure-Python rdchiral and is not the reference for template application —
  which is what the x86_64-linux golden derivations in PLAN.md phase 2 are
  for.
- Only freely usable template sets are wired up. `bkms_metabolic` has a pinned
  hash; the others in [`nix/weights`](nix/weights/default.nix) carry their
  reported licence and a `bundle` flag, and refuse to build until a hash is
  filled in.
