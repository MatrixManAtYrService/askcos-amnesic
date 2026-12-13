# Notes for the write-up

Raw material for a blog post about how the port was validated against
upstream, where the gaps were, and what got faster or slower. Not a draft.
Each entry says what happened, what it cost or changed, and where the
evidence is, so a post can quote a number and link the page behind it.

Add to this file when something is learned, at the time. The equivalence
pages say what is true now; this file keeps the order things were found in
and the guesses that were wrong, which the pages have no place for.

Last brought up to date: 2026-12-05, after phase 6 stage 2 (run 69).

## 1. The method, as it ended up

**One question per page.** "If this differs from upstream, is it rounding or
a degradation?" Every component has a page that states a bound, says why the
bound is that size, counts what was set aside and says what was not checked
(`docs/equivalence/README.md`). A README row gets a ✅ only when the running
upstream service confirmed it, not a recording of it.

**Two levels of evidence, not interchangeable.**
- A `nix flake check` against upstream's recorded answers. Runs anywhere, in
  a sandbox, on every change.
- An experiment on a fermenter: upstream's own stack, at upstream's pins, on
  x86_64, asked the same question as the port (`docs/fermenter.md`).

**Inputs are judged before outputs.** A comparison is a list of claims in
order (same canonical SMILES, then same fingerprint, then same templates,
then same scores), so a difference has an address. This paid for itself the
first time two arms disagreed on a score because they had been handed
different molecules.

**A port is a pure function of a recording.** Each ported module takes
everything its callees said, keyed by what they were asked, and says what is
missing when the recording is short. Three things came from that one choice:
- The check and the product run the same code. What was verified by replay
  is what runs live, unchanged (`amnesic/replay.mjs`).
- Upstream's planner can be run over the port's recording, and the port's
  over upstream's. That is the "crossing": both arms read the same
  expansions, so a difference can only be the planner's.
- The finished recording is the trace, the cache entry and the saved
  session at once.

**Crossed before end to end.** End-to-end agreement adds every error up and
says nothing about where one came from. The crossing isolates the planner;
the leaf comparisons isolate each model; end to end is then a measurement of
what is left, and each thing left had a name already.

**Upstream against itself is the floor.** Where upstream offers two routes
to one answer (single and batch endpoints), comparing them says how tight
any tolerance can be. scscore's two routes differ by 4.3e-7, the filter's by
8.9e-7. A port inside that is as close as the question allows.

**Every check has to be able to fail.** Each judge runs with a planted
difference it must refute; a claim that could not have failed (nothing
shared, nothing on each side of a threshold) is "undecided", not confirmed.
The hash-table check refuses to compile unless it is being compared with the
real libstdc++.

**A sensitivity measurement, with upstream alone.** Move every score by a
relative jitter and search again. At 1e-4 (the ports' measured error is
2.4e-5) MCTS's routes changed at 2 of 240 budgets and Retro\*'s at 3 of 20.
So a search is not continuous in its scores, upstream's included, and
"within tolerance" at a leaf does not by itself promise the same routes.

**A memo, and a rule about it.** A full run is about 15 hours, nearly all of
it upstream searching. `verify/askcos_verify/memo.py` keeps the expensive
answers under the hash of what made them, so a change to a comparison takes
minutes. The rule: iterate on kept answers, take a result only from a run
that read nothing (`fresh=true`). Run 69 was that run and reproduced run 68.

## 2. The gaps, in the order they were found

Each is labelled: **port bug**, **upstream behaviour** (deliberate or not),
**harness**, or **rounding**.

| Gap | Kind | What it took | Where |
|---|---|---|---|
| `tf2onnx` would not build on the laptop | tooling | The filter was ported whole to Rust instead of converted. Read node by node it is eleven matmuls and two activations | `fast_filter.md` |
| A score exactly on the 0.75 threshold | port bug, three times | Upstream rejects on `<`, so equal is kept. Three arms each wrote `>` and discarded it. Now one function all arms call | PLAN.md |
| `average_model_score` is not an average | upstream behaviour | It divides by the number of backends asked, not the number that answered. Reproduced, not fixed | PLAN.md |
| A template at the probability cut | rounding | Truncation by cumulative probability is a knife edge; 1 template set aside in 76 molecules | `retro_template_relevance.md` |
| Rank numbers moving by one | rounding | Two unapplied templates swap on a seventh-decimal logit; the rank counts them. Reported beside the answer, not inside it | `nix/browser/pipeline.mjs` |
| Hypervalent phosphorus | upstream behaviour | The old RDKit reads and writes five-valent phosphorus that the new one refuses. All from BKMS phosphate templates | `chemistry.md` |
| Tie order of one template's outcomes | upstream behaviour, unchosen | `rdchiral_cpp` returns a `std::unordered_set` in iteration order: libstdc++ upstream, libc++ under Emscripten. 858 of 1,194 multi-outcome templates differed; 39 of 75 molecules reordered | `live_expand_one.md` |
| Two molecules upstream "could not expand" | upstream bug | The template service returned a body that was not JSON; the caller logged "An error occurred" and reported a dead end | `live_expand_one.md` |
| Slow expansions becoming dead ends | upstream bug | Per-module request deadlines: a slow expansion returns nothing, the planner records no precursors, and how many depends on host load. No error reaches the user | `live_search.md` |
| Chemicals spelled differently | upstream behaviour | Upstream runs three RDKit releases: 2020.09.5 in the models, 2022.09.5 in `expand_one`, 2026.3.6 in the planners. They disagree on spelling (1,198 of 13,630 molecules) and on validity (361) | `live_search.md` |
| The route at the 200-route cap | rounding | Two routes tie exactly in upstream's filter scores (both saturate to 1.0 in float32) and differ by one float32 step in the port's. Sort, then cap | `live_search.md` |

How the end-to-end number moved as each was dealt with, same 12 targets and
four budgets:

| After | Searches naming the same chemicals | Searches listing the same routes |
|---|---|---|
| upstream's deadlines removed (run 64) | 1 of 44 | not comparable; one target unanswered |
| the planners' RDKit for the planners' questions (run 67) | 36 of 48 | 46 of 48 |
| libstdc++'s hash table in `rdchiral_cpp` (run 68, and 69 fresh) | 48 of 48 | 46 of 48 |

## 3. Decisions worth telling

**Conformity over a tidy dependency tree.** The port now ships two copies of
RDKit and a reimplementation of GNU's hash table. Neither is defensible as
engineering in isolation. Both exist because upstream's answer depends on
them, and the alternative was a tolerance for "different chemicals", which
is not a tolerance.

**Reimplementing `std::unordered_set` on purpose.** Upstream's order is not
chosen by upstream: it is whatever libstdc++'s 64-bit Murmur hash and prime
bucket growth give. Matching it meant writing that table
(`nix/chem/gnu_order.hpp`) and proving it against the real one over 2,000
rounds of random inserts, erasures, copies and moves. It moved identical
chemical sets from 36 to 48 of 48.

**Changing upstream to make it comparable.** The reference stack runs with
its request deadlines removed. That is a change to the reference, made
because with them in place upstream did not agree with itself from one run
to the next. It is the only change, it is in one file
(`nix/upstream/modules.nix`), and every page that depends on it says so.

**Refuse, do not stand in.** Where the port lacks something (Retro\*'s value
network, stopping on a chemical's history) it refuses the request. A neutral
stand-in would produce plausible routes that upstream would not.

**A VM, not a laptop, as the reference.** Upstream's pins only exist for
x86_64 Linux. The arm64 substitutes (a newer RDKit, `tensorflow-macos`,
pure-Python rdchiral) were close enough to develop against and wrong enough
that Retro\* could not run at all.

**One component changed, to stop it saying false things.** The askcos view
is meant to be upstream's own, but its footer said "Created using FastAPI
and Vue", linked MIT's privacy statement, and showed whatever commit `vite`
found in the checkout it built in. That commit matched neither our pin of the
frontend nor this repository. Since 2026-12-06 the footer instead names
ASKCOS's release label (read from the pinned gateway), the `askcos2_core` pin,
this repository's revision (`-dirty` when uncommitted), the framework, and
our own privacy statement. The rule this breaks is kept for everything else.

**"Amnesic" is not quite true yet.** Writing the privacy statement meant
listing what survives closing the tab. Upstream's frontend keeps search
history, the last target and settings in `localStorage`. The page was
forgetting its own work, but the frontend it hosts was not. The statement
says so. Clearing or scoping that storage is a later decision.

## 4. Guesses that were wrong

Worth keeping, because the post is more honest with them.

- **"The replay loop's cost is negligible."** Rerunning the search from the
  start after every expansion was about a third of the time at 100
  iterations and grows with the square of the budget. It also exposed a
  cubic `Tree::hops` (4.4 s to 155 ms once fixed).
- **"A jitter of 1e-4 changes nothing."** Stated as a prediction in the
  experiment; refuted every run.
- **"Matching the tie order may not be worth it."** The stage 1 page said to
  wait for a measurement of the cost. The measurement was 12 of 48 searches.
- **"The routes at the cap differ because upstream's expansion service
  returns results in another order."** The two graphs turned out identical,
  edge for edge. The cause was a float32 saturating to 1.0.
- **"The multiple rounds are upstream being re-asked after failures."** They
  are the covering rounds: the port filling in what upstream's planner asked
  for and the port's search had not.
- **"Fresh will take about five hours."** 14 h 45 min.
- **"A second copy of RDKit is the cost of conformity."** Said several times
  as if it were large. It is 2.0 MB, beside a 160 MB model.

## 5. Faster and slower

Read every number here with its caveat. Nothing has been optimised, and
nothing below was measured in a browser tab unless it says so.

### One search, both on the same VM

Run 69, 16 vCPUs, MCTS at 30 iterations, `bkms_metabolic`. Upstream is its
whole stack over HTTP on CPU, with deadlines removed. The port is node,
single-threaded WASM.

| Target | Upstream, s | Port, s |
|---|---|---|
| `CC(=O)Oc1ccccc1C(=O)O` | 939 | 242 |
| `NC(=O)c1ccccc1O` | 563 | 150 |
| `CC(=O)Nc1ccc(O)cc1` | 1,205 | 176 |
| `COC(=O)c1ccccc1O` | 3,135 | 326 |
| `N[C@@H](Cc1ccccc1)C(=O)O` | 1,125 | 214 |
| `OC(=O)CCC(=O)O` | 2,237 | 349 |
| `O=C(O)c1ccccc1O` | 715 | 250 |
| `CC(C)C[C@H](N)C(=O)O` | 760 | 149 |
| `O=C(O)/C=C/c1ccccc1` | 780 | 245 |
| `CCOC(=O)CC(C)=O` | 1,487 | 279 |
| `NCCc1ccc(O)cc1` | 902 | 177 |
| `COc1cc(C=O)ccc1O` | 1,861 | 285 |
| total | 15,709 | 2,841 |

The port is about 5.5 times faster here. **Why has not been measured.**
Upstream was not profiled, so this cannot yet be attributed to HTTP hops,
serialisation, the model servers or anything else, and a post should not
guess. Upstream's times also varied a lot between budgets of one target
(for several targets a smaller budget took longer than a larger one), which suggests
something other than the search's own work in them. The VM was lightly
loaded throughout (mean load 1.9 on 16 CPUs).

### Where the port's own time goes

The same 12 searches, 2,841 s in all:

| | Asked | Total, s | Each |
|---|---|---|---|
| the plausibility filter | 29,341 | 1,642 | 56 ms |
| the retro model and template application | 360 | 340 | 0.94 s |
| prices (DuckDB) | 16,227 | 128 | 7.9 ms |
| scscore | 15,523 | 124 | 8.0 ms |
| canonical SMILES, inside expansions | 29,701 | 113 | 3.8 ms |
| canonical SMILES, for the planner | 15,111 | 85 | 5.6 ms |
| replaying the planner (the loop's cost) | about 90 rounds a search | 12 to 57 per search | |

The filter is 58% of the port's time. It is scored one reaction at a time
(`web/runtime/expand.mjs`) where upstream sends a batch, and it is the first thing to optimise. The replay
loop is 5% to 16% of a search at this budget and is the part that grows
quadratically.

### Start-up

Node on the VM, run 69: chemistry 165 ms, the planners' chemistry 251 ms,
the seven WASM modules 257 ms, the ONNX session 4.4 s, the template set
0.46 s, DuckDB 4.6 s. Upstream's first `stack up` resolves conda
environments for tens of minutes and seeds Mongo for about twenty.

### One expansion

Run 61: the port took a median 4.5 s per molecule on the VM and 34 s at
worst; the same corpus on an arm64 laptop took a median 320 ms. Upstream's
time for the same expansions was not recorded, so there is no ratio.

### The pricer, node and a real tab

Run 49, one cold query each on a busy box, explicitly not a performance
claim: engine up 4.7 s in node and 4.6 s in a headless tab; 250 molecules in
one query, 1.7 s and 1.6 s; the catalogue in 104 ms over HTTP.

### Size

| | Upstream | The tab |
|---|---|---|
| the buyables | a Mongo collection, 744,180 documents | a 5.42 MB Parquet of the three columns the search reads (38.88 MB with every column) |
| the engine to query it | Mongo | 34 MB of DuckDB-WASM and a 3.0 MB extension: six or seven times the data |
| the template model | PyTorch under TorchServe | a 157 MB ONNX graph |
| the filter | a 56 MB TensorFlow SavedModel and TensorFlow | a Rust crate and the checkpoint's arrays |
| chemistry | one RDKit per service, three releases | two WASM builds of RDKit and rdchiral: 1.4 MB and 2.0 MB |

What the runtime page's host serves, uncompressed (`nix build .#browser-page`,
2026-12-05): the template model 160 MB, the filter's weights 56 MB,
DuckDB-WASM 33.8 MB and its Parquet extension 2.9 MB, ONNX Runtime Web
11.9 MB, the scorer 2.6 MB, the seven ported crates together 2.0 MB, the two
chemistry modules 1.4 MB and 2.0 MB. The ports are 1% of the download; the
weights are 80%.

### What got slower

- **The validation itself.** A full unmemoized run is 14 h 45 min, against a
  port that does the same searches in 47 minutes.
- **The laptop to the VM.** The port is about 14 times slower per expansion
  on the fermenter's VM than on the laptop (4.5 s against 320 ms).
- **Large budgets**, until the search resumes and does not replay.

### Not measured yet

- What a tab actually holds in memory, and the download over a real network
  with compression. (Time in a tab is in 5a.)
- Upstream's time per expansion, and where upstream's search time goes.
- The whole bundle's size with both chemistry modules.
- A second template set. Everything above is `bkms_metabolic`.

## 5a. The first search in a real tab (stage 3)

2026-12-05, Chrome on the arm64 laptop, the page served from localhost, the
six-row fixture catalogue, three iterations. Not a benchmark: it is the first
time any search ran in a browser at all.

- It worked the first time it was loaded. Everything that runs in the worker
  had already run under node through the same file
  (`web/runtime/assemble.mjs`); the tab differs only in where bytes come from.
- Boot, warm cache: 5.2 s. DuckDB 2.2 s, the ONNX session 1.4 s, the template
  set 0.3 s, both chemistry modules and all seven crates under 0.1 s together.
- MCTS, three iterations, through the dispatcher and the job queue with the
  page polling every 250 ms: 6.8 s. Retro\*: 7.0 s.
- The same search asked again: 0.25 s, answered by replaying the stored
  recording. That is one poll interval; the replay itself is milliseconds.
- The state file for both searches: 0.2 MB. Replayed under node with the
  crates alone (no model, no catalogue, no chemistry) in 30 ms, to the same
  digest the tab reported, which is also the digest the node arm of the same
  searches gives.

How it was checked: the tab saves a state file holding every recording and
the content hash of the answer each replays to. `state-replay` runs them
through the crates and must arrive at the same hashes. A recording edited
after saving is caught (`nix/live/gateway_check.mjs` plants one).

### The same on the VM, at a real budget (run 71)

Headless Chromium 158 on the fermenter's VM, the real catalogue, 12 targets,
30 iterations. `docs/equivalence/tab_search.md` has the table.

- 12 of 12 searches have the same answer in the tab as under node, by
  content hash, no tolerance. The first comparison in this project with
  nothing to explain.
- The tab was faster than node: 2,753 s against 2,845 s, every one of the
  twelve by 2 to 5%. Same WASM, same ONNX Runtime Web build, one thread in
  both. Not explained; the guess before measuring was that the tab would be
  slower, since every question crosses a worker boundary and prices cross
  two.
- Boot is 17.4 s cold on the VM against 5.2 s on the laptop. DuckDB is the
  largest part in both (6.7 s, 2.2 s), then creating the ONNX session
  (4.1 s, 1.4 s). Neither is the 160 MB download.
- The state file is 44.8 MB for 12 searches, 3.7 MB a search, where at 3
  iterations it was 3.7 MB for all twelve. It keeps every expansion's
  recording as text. That is the cost of "the trace, the cache and the
  saved session are one file", and stage 5 has to deal with it.
- Replaying that whole file with the crates alone: 29 s on the VM, for
  searches that took 46 minutes live. A search asked again in the tab comes
  back in 0.5 s.
- The page's JS heap reads 149 MB, which excludes the worker and all WASM
  memory, so it says little.
- A stage-name worry that came to nothing: the experiment's stage names
  leave out the budget, and the 30-iteration run followed the 3-iteration
  pre-flight at the same commit. It ran again and did not reuse (346
  expansions against 35). None of this experiment's stages is a
  checkpoint, so none is ever reused.

## 5b. Upstream's frontend on the runtime (stage 4)

What was learned putting upstream's Vue frontend on the page, before any
number. `docs/equivalence/frontend.md` is the page.

- **The frontend builds from source under nix with no fuss**: a lockfile, a
  dependency hash, and Cypress told not to download a browser. 38 MB of
  static files.
- **The patch really is one `fetch`**, five lines. Every API call but three (the
  chatbot, a CAS client and a name resolver) goes through `API.request`. What it does not cover is every
  picture: structures are `<img src="/api/draw/?smiles=...">`, loaded by the
  browser. Those need the service worker, which the frontend already has
  (a PWA plugin), so ours is loaded by theirs with a three-line change to
  the build config.
- **A person never calls the route that was validated.** Stages 2 and 3 put
  `/api/tree-search/mcts/call-async` beside upstream. The Tree Builder posts
  to `/api/tree-search/controller/call-async`, which files a saved result,
  runs the search and marks the result done; the page that shows routes
  then reads the result back by id, and the gateway *recomputes* route
  figures as it reads (`standardize_result_tb`). So the first real click
  needed five routes nothing had exercised.
- **Upstream's defaults are three refusals here.** The frontend's compiled
  defaults ask for the `reaxys` template set, a search bounded by thirty
  seconds of wall clock, and reacting atoms. This build has one template
  set, bounds by iterations so a search can be replayed, and has no atom
  mapper. "Refuse, do not stand in" was right for an API and is a first
  click that fails for every visitor. The way out that patches nothing: the
  frontend keeps its settings in `localStorage`, so a visitor with none
  saved is given some, written exactly as its own settings panel writes
  them. The iteration bound (30) is ours; there is no number of iterations
  that is thirty seconds.
- **Upstream's search ignores an option its frontend sets.** The frontend
  sends `return_reacting_atoms: true` with every tree search; upstream's
  planner sends `false` to `expand_one` regardless ("Tree search always
  disables atom mapping", in its own comment). Refusing it would have
  refused every search the UI can make. Read and not obeyed, as upstream.
- **A default that differs between the gateway and the module.** Retro\*'s
  `use_value_network` defaults to off in the module and on in the gateway's
  schema. The port had read "missing" as off, from the module. Through the
  gateway, missing means on. Found by reading the controller, not by a run.
- **Dates.** The gateway writes a `datetime` with no zone and the frontend
  appends a "Z" before parsing. An ISO string with a "Z" already on it shows
  as "Invalid Date".
- **One Step needs three other routes first.** Before it asks for an
  expansion the planner looks up the target's history, price and SCScore,
  and any of the three failing is a dialog that says "Error". The list of
  paths the page was asked for and did not have (`missing`) said which, in
  one look. That list is the 501's whole point.
- **The pictures were wrong before they were right.** Letting RDKit size the
  canvas to the molecule drew methanol as large as a steroid, because the
  network view scales each image to its node. Upstream sizes the canvas
  from the molecule's extent with a floor; copying that one function fixed
  it. Everything else of upstream's drawing (abbreviations, fragment
  splitting, highlighting) is not there.
- **The service worker caches the scripts that boot the page.** A rebuilt
  site kept running the old seeded defaults until the worker was
  unregistered. Fine for a release, a trap while developing, and a thing to
  design for when a build is replaced under a returning visitor.
- **A third copy of RDKit, by choice.** The gateway does its own RDKit work
  (validate, canonicalise, weights, drawing). Adding those four functions
  to the planners' module would have changed a binary every measurement was
  made with, so they are a third 2.6 MB module. The two measured modules
  were checked to be byte-identical before and after (same SHA-256).
- **Where the runtime lives is still to move.** Here it boots inside the
  frontend's own document. The plan has it in a shell with the frontend in
  an iframe; that is stage 5.

On the fermenter (run 74, headless Chromium, real catalogue,
`CCOC(=O)CC(C)=O`): One Step 7.1 s and 58 precursor sets; Build Tree 416 s
and 200 trees shown; the state file 7.1 MB, replayed in 6.9 s to the page's
digest. The same digest came out of run 73, so two runs of the UI gave the
same answer.

- **The first fermenter run refuted a claim, and the claim was wrong, not
  the page.** The driver gave the Tree Explorer three seconds to ask for
  its structures. On the laptop that was plenty; on a VM 14 times slower
  with 200 trees it was not. A check tuned on a fast machine.

Candidates for upstream, not filed:

- `result_id: str = str(uuid.uuid4())` as a field default in four input
  models (`controller.py`, `mcts.py`, `retro_star.py`, `multi_target.py`):
  the call runs once, when the class is defined, so every request that does
  not set it shares one id for the life of the process. The async paths
  overwrite it; a sync call does not.
- `results/list` sorts by `dt`, which the gateway never sets.
- A route's `precursor_cost` is `None` if any leaf's price is falsy, so a
  leaf priced at zero makes the route unpriced.

## 5c. Save, close the tab, load (stage 5)

- **The claim that carries the name.** A second browser, started from
  nothing, loaded a 7.1 MB file and showed a 200-tree result in 22 s
  without the 160 MB model ever being fetched. The search had taken 432 s.
  Same digest (`8dcac01e7bde`) as the page of runs 73 and 74, which had no
  shell. Run 77.
- **A saved result holds no result.** The row names a recording; opening it
  replays the planner over what the model said. That is why loading needs
  seven small crates and not a model, and it fell out of stage 0's design
  without being aimed at.
- **Loading in parts changed what "boot" means.** 15.4 s became 0.5 s on
  the VM. DuckDB is now the largest single wait (10 to 12 s there), and it
  is paid by a page that only wants to show a saved result, because the
  frontend asks for prices as it opens one.
- **Load merges.** Rows are added, last writer wins. Decided with the user
  2026-12-06: fine for now; sharing part of a session would need the data
  model rethought, and until then the way to share something small is to
  build it on a blank page.
- **A file cannot be called stale by a page that has loaded nothing.** The
  page knows its own datasets' hashes only once the live part is in, and
  loading a file must not be what fetches a model. So staleness is unknown,
  then a list.
- **The frontend in an iframe needed almost nothing**: its boot script
  looks for the runtime on the parent first. The shell mirrors the frame's
  address into its own `#` so a reload returns to the same place.
- **A nine-hour non-run.** Run 75's injected script ran before the shell's
  module and threw in the first second. The harness, seeing a failed
  command and no outbound route (the attach had dropped), took it for a
  failed download and waited for a connection. From outside, a stalled run
  and a long search look the same. The harness now waits only when the
  output reads like a failed fetch, and for 30 minutes at most. It did not
  show by hand because a person's Chrome has the page loaded long before
  anything is driven.
- **Unexplained:** one hand test on the laptop searched in 93 s where 14 s
  was usual, with only the numeric WASM slower (about 6x) and RDKit's calls
  unchanged. Suspected: the browser extension's debugger holding WASM in
  its baseline compiler. Not shown. The fermenter's 432 s against 416 s
  rules out the build.

## 5d. Another machine (stage 6)

- **"Works on localhost" hides two rules.** A browser waives HTTPS for
  `localhost`. From any other machine, plain HTTP means no service worker
  and no isolation. Every earlier stage ran at `localhost` and none could
  have seen this.
- **Listing requests beat unplugging.** The driver blocks every hostname
  and records every address asked for. The first run named
  `fonts.googleapis.com`: upstream's frontend loads Roboto from Google at
  start. Unplugged, that fails silently into a fallback font and nobody
  notices.
- **A race that only a network shows.** Structures come through the
  frontend's service worker, registered after the page loads. On one
  machine the worker always won. Over a network, a fresh browser loading a
  saved session lost every time: right text, right digest, no pictures.
  The digest could not catch it; only the count of drawings did. Fix: the
  shell registers the worker and makes the frame afterwards.
- **Isolation cost nothing.** All three headers, `require-corp`, and the
  frame, the workers and DuckDB's worker carried on. Nothing uses threads
  yet, by choice: one thread keeps floats identical to node's.
- **Figures.** Laptop, files from the VM over the network: cold search
  59 s (10.5 s of it the model arriving), saved result 4.4 s, 14.1 MB
  session for ethyl acetate over the real catalogue (4,300 chemicals).
- **The 93 s mystery closed.** Same laptop, headless, no extension: 15 s.
- **Upstream candidate, minor:** the frontend depends on a third-party
  font host at runtime; a deployment on a closed network gets a fallback
  font.

## 5e. Written from the code, then asked (the routes, runs 78 to 80)

- **Reading the code got 42 of 50 right.** The routes were written from
  upstream's source with no upstream to ask. The first comparison found
  eight steps off: an extra field, two missing nulls, a message that should
  have been empty. None would have broken the frontend, which is why
  driving the frontend never showed them.
- **The documentation was wrong in the other direction too.** Three things
  written down as "less than upstream" were not: upstream's lookup has no
  lead time either, upstream draws SVG by default, upstream's unasked
  reacting atoms are as empty as the port's. The check that caught these
  reports a *documented* difference that fails to appear. A list of known
  gaps rots unless something tests that the gaps are still there.
- **The figure that mattered held first time**: a saved result's
  standardised form has no differing path against upstream's.
- **Do not fix a shape where it is recorded.** The one-step keys were added
  on the route, not in `upstreamResults`, because every saved recording
  holds that shape and every digest is over it.
- **Upstream candidate:** `get-current-user` returns `hashed_password`.
- **Upstream has the historian seeded on the fermenter** (ethanol: 7 as
  reactant, 3 as product), so precedent counts can be compared when they
  ship.

## 5f. A second template set (pistachio), first measurements

Measured 2026-12-06, before any comparison with upstream:

- **It is six times the size.** `pistachio.mar` is 801 MB; the converted
  graph is 908 MB against `bkms_metabolic`'s 164 MB, and it has 219,536
  templates against 7,984 (94 MB of template text against 3 MB). The
  earlier estimate of "about the same again" was a guess and was wrong.
  Nearly all of it is the last layer: one row of weights a template.
- **It ran with no change to the port.** Under node, ibuprofen expands to
  215 precursor sets in 7 s all told; node's peak memory was 4.4 GB.
- **It runs in a tab.** Chromium 155 on an arm64 laptop, files from the
  same machine: model bytes 1.0 s, ONNX session 1.5 s, template set 1.2 s,
  and a 30-iteration search of ethyl acetate in 12 s. Not measured: the
  tab's memory, a slower machine, a network.
- The conversion's own check, ONNX against PyTorch, is 9e-4 on a logit
  where `bkms_metabolic`'s was 6e-5.
- Open: whether 0.9 GB is something a visitor should be sent, or whether
  it is halved (float16, with an error to measure) or kept behind the
  dataset switch and fetched only when chosen.

### One step against upstream (run 81, commit `bd18d77`)

The same experiment `bkms_metabolic` went through, with `model=pistachio`.
Upstream's stack served both sets; Mongo held 227,520 templates.

- **Over upstream's recording** (the orchestration, upstream's own leaf
  answers replayed): 75 molecules, 923 outcomes, the same precursors in the
  same order with the same properties and ranks; 1,846 scores, worst 4.1e-16
  relative. Nothing differs.
- **Live** (nothing of upstream's in the loop): the same 921 precursor sets
  survive for 75 of 75 molecules, in the same order. Canonical SMILES,
  prices, weights and ring counts identical; plausibility within 3.1e-6;
  SCScore within 6.2e-7.
- **The one bound that did not carry over**: the template model's score.
  The claim is "within 1e-4", set for `bkms_metabolic`. For pistachio 20 of
  2,029 retro results and 11 of 921 precursors are outside it, worst 5.2e-4.
  Category: rounding. The conversion alone was measured at 9e-4 on logits
  for this model (6.3e-5 for `bkms_metabolic`); a model with 27 times the
  outputs has a wider last layer to accumulate over. No precursor changed
  place. The bound has to be stated per model, and the experiment still
  enforces 1e-4 for both, so it reports this as refuted. Not yet changed.

### The tab holds both, and what pistachio costs it

The site now has `model/<name>/` a set and `model/sets.json`; the live tier
loads no model, and a set is fetched inside the first question that names
it. Asking one step of each in headless Chromium on a laptop: only `replay`
loaded before; `bkms_metabolic` joined the session's datasets after the
first question and `pistachio` after the second; `reaxys` was refused by
name with both listed.

Memory, by `performance.measureUserAgentSpecificMemory()` on an isolated
page, one step of ibuprofen at 1,000 templates:

| | whole page |
|---|---|
| started | 70 MB |
| after `bkms_metabolic` (and DuckDB, the filter, the scorer) | 1.17 GB |
| after `pistachio` as well | 6.41 GB |

So pistachio costs a tab about 5 GB, six times its file. Node peaked at
4.4 GB for the same model. This, more than the 0.9 GB download, is what
decides who can use it: a laptop with 16 GB can, a phone cannot. Where the
5 GB goes (the fetched bytes, ORT's copy, the parsed graph, 219,536
compiled templates) is not measured.

### Where pistachio's memory goes (measured 2026-12-06, a laptop)

Under node, resident memory after each loading step, garbage collected
before each reading:

| step | `bkms_metabolic` | `pistachio` |
|---|---|---|
| the ONNX file read | +165 MB | +909 MB |
| session created, file dropped | about 420 MB kept | 1.3 to 1.9 GB kept (three runs; 2.2 to 2.9 GB resident with everything before it) |
| template set built | +29 MB (27 MB of WASM memory, 3 MB of text) | +734 MB (735 MB of WASM memory, 94 MB of text) |

- **The model is one layer.** `Gemm, Relu, Gemm`; the output layer is
  219,536 by 1,024 floats, 899 MB of the 908 MB file.
- **ONNX Runtime Web keeps about twice the weights or more.** The same with
  graph optimisation off (2.06 GB resident against 2.25 GB), and with the
  weights in a separate file passed as `externalData` (1.94 GB). So it is
  not the optimiser and not the protobuf copy alone.
- **The compiled templates are ours**: 3.3 KB a template, eight times
  their text, all 219,536 compiled up front though a question applies at
  most 1,000.
- **The tab is larger than node by about 1.8 GB**: pistachio alone, no
  other set loaded, 4.87 GB in the runtime worker and unchanged after 30 s,
  against about 3.1 GB resident under node. Not explained. A browser counts
  a WASM memory at the size it has grown to, and node's resident figure
  counts only pages touched, which is the first thing to check.

What each lever would buy, none tried: compiling a template when it is
first applied, about 0.6 GB, no answer changed; 16-bit weights, half the
download and an unknown share of the memory, every score moved; 8-bit
weights for the output layer, a quarter of both, scores moved by more. The
user's view (2026-12-06): pistachio's cost "may be a necessary evil", and
the page needs a guard so that a phone does not load it by accident.

### What was done about it (2026-12-06)

- **A template row is kept as text and read when applied.** 735 MB became
  199 MB and making the set 2.8 s became 0.85 s; the same bytes out for
  four molecules. The "compiled templates" were not compiled at all: each
  was a parsed JSON map held in key order, which is what cost 3.3 KB.
- **The page with pistachio loaded: 4.41 GB**, from 4.94 GB. With
  `bkms_metabolic`: 1.15 GB.
- **The guard.** `model/sets.json` carries each set's download and that
  measured memory. A set at 2 GB or more is refused by name with its cost
  until allowed in the amnesic view's Datasets panel; allowing is forgotten
  on reload; a search already in the store replays without asking. Driven
  in headless Chromium: refused (422, nothing but `replay` loaded), allowed
  by the panel's button, answered.
- **`navigator.deviceMemory` is not evidence.** The same laptop reported 4
  and then 8 on two runs of Brave's Chromium, which randomises it. The
  panel words its warning from it, and the guard does not depend on it.
- Not done: a check of the guard under node; what the frontend shows a
  user for the refusal.

### The search (run 82), and rounding with leverage

Both planner claims confirmed (1,200 and 100 searches). End to end, 42 of
48 searches explored the same things; in 6, upstream explored a few more,
and 6 of 927 routes were upstream's alone. Cause, found by asking upstream's
model directly: the cumulative-probability cut. At 0.999 the tail is worth
5e-7 a template, so the conversion's 1e-4 on the leading scores moves the
cut by hundreds of ranks (972 against roughly 700 for one molecule; 215
precursors against 181). Blog case: a bound that is harmless on every
number it is stated for, and not harmless on a threshold downstream of
their sum. `bkms_metabolic` showed one template of it; pistachio shows 34.

### "No precursor found" (found by the user, by hand, 2026-12-06)

One Step on paracetamol said "No precursor found". The frontend had
pistachio in its settings, the guard had refused with a 422 and a full
sentence of why, and upstream's frontend shows any failed expansion with
those three words. A refusal by name is worth nothing if the page that
asked throws the name away. The shell now says the reason on its bar. Blog
case: the port's rule (refuse by name, never substitute) needs a second
half, that the name reaches a person, and the application in the frame is
not ours to change.

Run 85: pistachio, MCTS, in a headless tab on the fermenter, 12 of 12 the
same as node. Run 84 (Retro\*, `bkms_metabolic`) was reported refuted and
was not: 11 of 12 searches are refused in both arms with the same words
(upstream's Retro\* raises on a precursor RDKit cannot read, and
`bkms_metabolic` makes pentavalent `[PH]` phosphates all the time), and a
refusal leaves no row to compare by hash. Harness artefact, fixed. The
finding under it is upstream's: Retro\* with this template set fails for
almost every target.

### Step C begun (2026-12-07)

- `/` now goes to the shell; `#alone` keeps the frontend by itself. The
  user had opened `/` and found no bar.
- Forgetting was first a delete operation, and the driver for the view
  found what that means: forget everything, load the file saved a minute
  earlier, and nothing comes back ("5 operations, 0 new here"), because a
  later delete beats an earlier write. Right for a merge, wrong for a
  person. Forgetting now drops the row with no trace; deleting a result in
  the frontend is still a delete. Found by the first automated run of the
  panel, not by the hand test, which never loaded after forgetting.
- Planner settings: the user's "No precursor found" came from settings
  saved in the browser, which no session file holds and no view showed.
  They are now shown, with a warning when they name a set the build lacks.
- The shell stays ignorant of the application: the planner section is
  handed to it as a panel by `web/shell/main.mjs`.

### The debug recording exists (2026-12-07)

Start, stop, save, in the amnesic view. A recording made in headless
Chromium of two One Steps (one refused by the pistachio guard), a
3-iteration search and one path the build lacks: 6 events, 34 KB.
Converted, its two expansions were read by `live.read_callees`, the reader
the comparison with upstream uses, with all eight kinds of callee present.
So "it looked wrong in my tab" can now arrive as a file that goes through
the same comparison as an upstream bump. Not done: laying a tab's recording
beside upstream's answers for the same molecules, which is the demo.

### The session file's size, and the list of what is here (2026-12-07)

- One 30-iteration search at 1,000 templates: 33.1 MB of JSON, 1.7 MB
  gzipped. The retro answers repeat long CoA SMILES thousands of times.
  Save gzips, Load reads either. Slimming the rows was not needed.
- "What this build answers" now lists upstream's 35 startable modules by
  upstream's names: 6 here, 29 not. The names are read from upstream's
  configuration at the pin and the build fails if `web/shell/modules.json`
  says nothing of one or names one upstream dropped. It is still a
  hand-written status per module; what is checked is that none is missing.
- Run 89: pistachio's one step at the 1e-3 bound, every live claim
  confirmed, worst 5.63e-4.

## 6. Cases for the debug-recording demo, and for upstream

Candidates for "start recording, reproduce, save the session", and for
issues against upstream. Nothing has been filed.

1. **Deadlines turn slow expansions into dead ends.** Routes change with
   host load and no error is shown. Bug.
2. **A model service's non-JSON body is read as "no precursors".** Two
   molecules in the corpus. Bug; whether it happens every time is unknown.
3. **Three RDKit releases in one request path.** The planner drops
   precursors the expander produced because its RDKit cannot read them.
   Probably unintended.
4. **BKMS templates emit five-valent phosphorus** that only the old RDKit
   accepts. Data, rather than code.
5. **Outages that look like chemistry.** A pricer failure returns 0.0, which
   means "not buyable"; a filter failure substitutes 0.5, which discards
   every precursor. One gives a search that never ends, the other a search
   that finds nothing, and neither raises.
6. **`average_model_score` divides by the backends asked.** Behaviour,
   possibly intended.

## 6c. The goal moved, and `reaxys` turned out small (2026-12-07)

**The audience changed.** More people turned up who want ASKCOS without a
32 GB machine and without MIT's servers; the conference presenter became
the lesser case. The plan was reordered around one link that a newcomer
follows, a default that matches a guest session at askcos.mit.edu, and data
named by hash with any number of hosts (PLAN.md, "A link that builds a
local world"). There is a date: a visit to MIT in a few weeks.

**Every weight and seed file is a Dropbox share link**, in upstream's
`download_data.sh` and so in `nix/weights`. A hash pin protects this build
from a changed file and nobody else. Blog case, and a thing to raise with
upstream in person rather than file.

**`reaxys`, upstream's default set, had never been fetched here.** The
worry was that it would cost a tab what `pistachio` does. It does not:

| | templates | download | page after one step |
|---|---|---|---|
| `bkms_metabolic` | 7,984 | 168 MB | 1.14 GB (1.15 on record) |
| `reaxys` | 163,723 | 258 MB | 1.45 GB |
| `pistachio` | 219,536 | 1.0 GB | 4.41 GB (on record, not re-run) |

One step of ibuprofen at 1,000 templates, a headless Chromium-family
browser (Brave) on the arm64 laptop, the page served isolated from the same
machine with the six-row fixture catalogue,
`performance.measureUserAgentSpecificMemory()`. The control reproduced the
figure on record to 1%. `reaxys` answered 181 precursors in 2.4 s, its
fetch and session included, with no change to the port; the conversion's
own check, ONNX against PyTorch, is 7.6e-5 on a logit.

- **The guess was wrong in the cheap direction.** Three quarters of
  `pistachio`'s template count, a fifth of its graph. 201 MB over 163,723
  templates is about 300 floats a template, where `pistachio`'s last layer
  has 1,024: so probably a narrower layer before the last. That is
  arithmetic; the graph's shapes were not read.
- Not done: any comparison with upstream; a search; the real catalogue; a
  machine with 8 GB; the fermenter. The measuring hook was a script handed
  to `headless.mjs` by `--inject` and is not in the repository.

**Beside a guest session at MIT, the same day** (`docs/equivalence/guest.md`).
One step of paracetamol with `reaxys`, the frontend's own body posted to
both: 175 of MIT's 176 precursors, model scores and plausibilities equal to
four places, the one missing at model rank 176 with a score of 4.0e-6. That
is the first time the port has been held to the public service and not to a
stack this project stood up, and to a set nobody had compared.

- **The loudest difference was not a port at all.** `precursor_score` was
  -730 here and -0.0143 there for the same precursor. `amnesic-site` serves
  a six-row fixture catalogue unless handed the real one, so nothing is
  buyable and the heuristic ranks by something else. Every experiment
  passes the real catalogue; a person running the first of the two commands
  the README gives does not.
- MIT's public deployment serves six template sets and all 35 modules, and
  asks Google for fonts and a tag manager.
- Not a first visit on either side: both browsers held saved settings.

### `reaxys` against upstream: nothing to report, which is the report (2026-12-08)

Runs 91 and 92, commit `01d0e89`. Every claim confirmed at the default
bounds on the first run, with no change to the port: 977 precursor sets in
the same order over 75 molecules, model scores within 1.7e-5, and 2,603 of
2,603 routes over 48 searches. Page: `docs/equivalence/reaxys.md`.

- **The third set is the first with no caveat.** `bkms_metabolic` set one
  template aside at the probability cut; `pistachio` moved the cut and lost
  6 of 927 routes. `reaxys` did neither. Its conversion error (7.6e-5 on
  logits) is nearer `bkms_metabolic`'s than `pistachio`'s, though it has
  three quarters of `pistachio`'s templates. Why `pistachio` converts ten
  times worse is still not known.
- It is not far from the edge: a jitter of 1e-4 on the port's expansions
  changed the routes at 2 of 240 MCTS budgets and 3 of 20 Retro\* budgets.
- **MIT's extra precursor is MIT's.** The guest session returned 176 for
  paracetamol and this build 175. The pinned stack and the port agree with
  each other, so the difference is between MIT's deployment and upstream's
  pinned sources (or the two requests). Not run down; a question to ask in
  person, not an issue to file.
- Cost of adding a set to the comparison: one line in `templateSets`, a
  seed profile, a 36 MB push, and about 80 minutes of fermenter for the
  first run (the stack rebuilt and Mongo seeded again).

## 6d. Under a path, on somebody else's host (2026-12-08)

- **Upstream's frontend was already relative** (`base: "./"` in its vite
  config). What was not: the router's history base, two `ketcher/dist/`
  script addresses, one `href="/results"`. Everything else that broke under
  `/askcos-amnesic/` was ours: fonts by `url("/fonts/…")`, no icon link so
  the browser asked the host's root for `/favicon.ico`, the service
  worker's denylist anchored at `^/api/`, the shell's absolute script
  addresses.
- **One source for the path: `<base href>`.** The build writes it into
  `index.html` and `404.html`; the router, the boot script and the shell
  read `document.baseURI` or their own address. Nothing is compiled with
  the path in it, so the same build serves at the root for the experiments
  and under a path on Pages.
- **None of it showed at the root.** Every experiment before this served
  at `/`. A stand-in that behaves as Pages does (no headers, `404.html`
  with a 404, a redirect for a directory without its slash) found them
  in one visit. The stand-in's behaviour is from GitHub's
  documentation and has not been held against the real thing.
- **A chunk is 64 MiB; a file's name is the hash of its chunk list.** The
  largest file the app's host gets is DuckDB's engine, 34 MB, under the
  100 MB a git host takes. The data is `chunks/<sha256>` and nothing else,
  so a mirror, the browser's origin storage and a folder a user picks are
  one layout, and two files sharing a chunk store it once.
- **A host is a hint.** The manifest lists sources in order; each answer is
  hashed before use. A wrong answer costs one request and is reported with
  the host's name and both hashes; the next source is asked. This is what
  lets data sit in a bucket nobody has to trust.
- **Whole chunks, never ranges, is the privacy position.** After the first
  visit the data's host hears nothing. Measured: the second visit made no
  request to another origin. It still asked the app's host for the app.
- **A request log that counted refused bytes as fetched** was the one fault
  the node check caught in the new code before a browser saw it.
- **Cost on record:** 101 MB of app, 487 MB of data without `pistachio`,
  15 chunks. A first visit that runs one step and a search with
  `bkms_metabolic` takes 10 chunks, 229 MB.

- **The real host found what the stand-in did not** (first deploy,
  2026-12-08). Upstream writes about twenty links as computed
  whole-page addresses at the root (`:href="\`/network?tab=IPP&target=…\`"`);
  the earlier search was for fixed `href="/…"` and found one. On Pages
  the home page's link to the planner left the site's path and got
  GitHub's 404. The drive never clicked a link. All are now made relative
  at build, and the build fails if one remains.
- **A first visit was a white frame for a minute.** The frame waits for the
  service worker so the first structures can be drawn, and the worker is
  active only after it has fetched its whole list: 203 files, 33 MB. From
  the same machine that is instant; from Pages it was about a minute. The
  frame now says what it is waiting for. Not measured: how much of the
  list a first visit needs.

## 6e. The first screen (2026-12-08)

- **A place and a configuration share one fragment.** The shell already
  kept the application's place after the `#`. A link's profile is
  `#profile=…`; it is read, removed from the address, and the fragment is
  the place again. A browser sends neither to a host.
- **A link names data and settings, and the reader refuses anything
  else.** Not "ignores": a profile with a key it does not know is an error
  on the screen. That is the whole of the defence against a link growing a
  way to name code.
- **Approval is remembered, permission is not.** What was approved on the
  first screen is kept in the browser, so the same link opens straight
  through. A set allowed later in the amnesic view is forgotten on reload,
  as the heavy sets always were.
- **"Offline" needed three stores, not one.** The data by hash in origin
  storage (step 3); the frontend in its own service worker's cache
  (upstream's); and the runtime's code, which neither held, in a cache the
  page fills on approval. The third was the gap: a second visit in step 3
  made 106 requests of the app's host.
- **And then fonts.** Upstream's worker is told to keep
  `js,css,html,ico,png,svg`. With the host stopped every icon was a box.
- **A test that kills its browser does not test what a browser keeps.**
  `localStorage` is written out on a timer and on a clean exit; origin
  storage is written at once. The first run kept the data and lost the
  approval.
- **Unplugging beats counting.** The first plan for "asks no host after
  Run" was to count requests after a moment. A browser's own check for a
  newer service worker would have been in the count, and explaining it
  away is weaker than stopping the hosts and watching the search answer.
- **The first screen is where the minute went.** Step 3's first real visit
  was a white frame for a minute while 33 MB arrived. It is now a row with
  a progress bar that somebody chose to start.

- **A promise returned from a polling helper is waited for.** `until(() =>
  shell.ready)` meant "until the shell exists" for as long as `ready`
  resolved by itself. Once it waited for an approval, the two scripts that
  were about to approve waited on it instead, with no error. And the driver
  that timed out left its server and browser running, so the experiment
  stayed "running" overnight: a timeout that does not end what it started
  is not a timeout. Found only because the regressions were run again.

## 6f. The buyables were six rows (2026-12-09)

- **The hosted site had been pricing everything at 0.** Step 1's list said
  so (line 4) and called it the cheapest to close; it stayed open through
  two deploys because every check of the hosted site asked whether a search
  *answered*, and one does with no prices: 119 chemicals and no route. With
  the real catalogue the same search finds 4 routes. A check that would
  have caught it is one line: a price that is not 0.
- **A catalogue divides by vendor exactly**, because upstream keys a row by
  compound and vendor. So "which vendors" can be a choice on the first
  screen with no approximation, and the six files together are the
  collection. The "none" among the sources (line 9) was the fixture's.
- **The conversion had one import too many.** `buyables.py` took a constant
  from `pricer.py`, which imports the experiment framework; the site's
  build could not run it. The constant moved. A module that a build needs
  should not reach a module that a comparison needs.
- **Upstream's seed files have no checksums and live on Dropbox.** The
  build now pins the four as fetched on 2026-12-09. If upstream replaces
  one, the build fails by hash, which is the wanted outcome and will look
  like a breakage.

## 6g. Closing the guest list (2026-12-10)

`docs/equivalence/step5.md` has the results. What is worth a paragraph:

- **A wall clock and a replayable search are not at odds.** The refusal
  ("a search bounded by a clock could not be replayed") was right about the
  clock and wrong about the search. Run the search of one iteration, then
  two, over one recording, until the clock says stop; keep the count. The
  clock is consulted once. About 1% over a plain search, because the loop
  was already one replay a question.
- **Upstream candidate: the frontend never gets a precedent count for
  BKMS.** It asks the historian by the template set's name,
  `bkms_metabolic`; the rows of `historian.bkms_metabolic.json.gz` say
  `bkms`. Seen in the seed file, then confirmed against upstream's gateway
  on the fermenter (run 113: asked by `bkms`, ethanol 7 and 3; asked by
  `bkms_metabolic`, 0 and 0). Not filed.
- **Upstream quirk: `canonicalize` in the historian's body is not read.**
  The method is bound to its route as written, so FastAPI takes its lists
  from the body and its booleans from the query. The frontend never sends
  it. Found because the comparison asked both sides "as written" and
  upstream canonicalised anyway (run 113). The port now reads the query.
- **The ground truth was a number written down three days earlier.** MIT
  showed a guest "9262 precedents as reactant, 2078 as product" for
  4-aminophenol. The Reaxys file is keyed by md5; the md5 of
  `Nc1ccc(O)cc1` finds a row saying 9262 and 2078. The build now fails if
  it does not.
- **Half the largest download, for a key that is not upstream's.** 347 MB
  under upstream's 128-bit decimal key, 148 MB under its upper 64 bits,
  no two chemicals of 17.6 million sharing one. Measured before chosen.
  It also means no file of counts carries a structure.
- **A check that had been failing.** `live-expand-smoke` asked for a set
  "that is not loaded" by the name `reaxys`, which has been loaded since
  step 2. Nobody had run the whole of `nix flake check` to the end since.
- **Moving one thing moves the comparison.** Giving the node runtime
  BKMS's counts made every tab search differ from its node twin (run 116,
  0 of 12), because the site a run drives had none. Both hold them now.

## 6h. A world in a folder (2026-12-10)

`docs/equivalence/step6.md` has the results. What is worth a paragraph:

- **It was nearly free, because of two earlier choices.** A store was
  already "a directory with the layout a source serves", so writing a
  folder is the origin store's code pointed at another directory. And
  everything fetched already went through one hash check, so a folder is
  one more *source*: a fetch that answers `folder://` from files. No second
  path for trusting bytes.
- **Loading does not need the API that saving needs.** A chunk is named by
  its hash, so a plain folder input, which gives files with no structure
  worth trusting, is enough. Firefox and Safari can be built from a folder
  they could not have written.
- **A replayed answer proves nothing about the data.** The first version
  of the test compared answers and dataset hashes, and the second browser
  had no hashes at all: every question was in the folder's session and was
  replayed without a model loaded. The test now asks something the session
  does not hold.
- **"Network error" was a full disk.** The laptop had 2.6 GB free, from
  the test's own leftover work directories, and the browser refused
  `Cache.put` with a message about the network. Worth a line for anyone
  whose first screen fails that way.

## 6i. The first model after the search (2026-12-11)

A person clicked the frontend's Condition Recommendation tab and the bar
said `refused: not in this build`. `docs/equivalence/context_recommender.md`
has what followed. What is worth a paragraph:

- **The model was the small part.** Twenty-four dense layers, 155 MB,
  ported in an afternoon and equal to upstream's TensorFlow service on the
  first run that got past the type checker (run 126: 5580 conditions named
  alike, in order). The decisions around it were the port: upstream cuts
  the network into seven pieces and calls them 51 times a reaction, and
  every one of those calls ends in "take the best k", which is a
  comparison of floats.
- **Upstream ranks by asking for ranks, and fails on a tie.** It calls
  `scipy.stats.rankdata` and then looks for the integers 1 to 18 in the
  result. Two equal scores share the rank 3.5, the lookup raises, a bare
  `except` turns that into `[[]]`, the route unpacks two values from one,
  and the caller gets a 500 with no reason. Not met in 310 reactions, and
  not unreachable: the nearest two scores were 1.5e-4 apart. A candidate
  for an upstream issue; not filed.
- **Every failure upstream has here is a 500 with no words.** Not a
  reaction, a molecule that cannot be read: one `except Exception` and a
  log line nobody asking sees. The port fails the same requests and says
  which and why, on the bar. Same answers, more said. Also a candidate.
- **The solvent scores are a CSV split on commas**, so the one row whose
  name has a comma in it (`"Reaxys Name DMF (N,N-dimethylformamide)"`, a
  quoted field) is filed under the half before the comma and never
  matched: a condition in the solvent so named gets no score where the
  file means "unscored, 7". Small, and reproduced, since the port is held
  to upstream. A third candidate.
- **A second worker cost nothing but the model**, because it was given no
  chemistry. The plan had worried that every module in its own worker
  meant an RDKit each. This one asks the worker that already has RDKit for
  two lists of bits and holds 156 MB of floats. That will not work for a
  module that is chemistry all the way through.
- **Fixing the tab showed the next refusal.** The bar holds one refusal at
  a time, and behind the conditions request was a tooltip the same tab
  asks for. Upstream serves three paragraphs of text from Python files;
  they are now served here, and the build fails if they stop being
  upstream's. The lesson is about the bar: a list would have shown both.
- **And it did find one.** `top_combos[:n]` twice in a row reads as a
  slip that does nothing. For a negative `n` it cuts from the end twice,
  so "all but the last" is sixteen conditions beside seventeen scores.
  The port, the numpy transcription and the reader all had seventeen. Run
  130 against upstream's gateway said sixteen. Nobody sends `-1`; that is
  not the point. A fourth candidate for upstream: validate the count.
- **The comparison's own client was reset twice** (runs 127, 129) before
  it was understood: upstream's gateway closes a connection after a 500
  without a `Connection: close`, and a client that keeps connections alive
  writes its next request into a closed socket. Earlier steps had no 500s.
- **The transcription could not have caught a shared misreading.** The
  TensorFlow in nixpkgs no longer reads a Keras 2.0.2 model, so the
  build-time probes are upstream's arithmetic rewritten in numpy by the
  same reader who wrote the Rust. They agreed at once, which said little.
  The fermenter's upstream is what made it evidence.

## 6j. The second model, and a bug that depends on the operating system (2026-12-11)

The next refusal on the bar was `POST /api/forward/controller/call-async`:
the Product Prediction tab. `docs/equivalence/forward_wldn5.md` has what
followed. What is worth a paragraph:

- **"The forward predictors need beam search" was wrong for the one that
  mattered.** The plan filed all three under sequence models. The
  frontend's default is WLDN5, which is two graph networks and a
  combinatorial search between them: no decoding at all, 20 MB for both
  trained models, MIT. Reading what the frontend actually sends, before
  reading the plan's table, is what found that.
- **Upstream's product editing reads memory it has freed, and its answers
  depend on the allocator.** `edit_mol_smiles` removes a bond and then
  asks the removed bond its type to decide two special cases for aromatic
  nitrogens. On Linux the freed bond still reads as what it was. On a Mac
  the allocator zeroes freed memory and the special cases never run. The
  port was first checked against upstream's own Python on the laptop and
  matched 6,068 of 6,090 candidates; the 22 were all aromatic nitrogens,
  and the transcription was right where the reference was wrong for the
  machine upstream deploys on. The port takes a switch, the build records
  which way its reference read, and the fermenter's control arm says the
  service reads it as Linux does: the other way, 88 requests of 646
  differ. A candidate for an upstream issue, and the best single case in
  these notes for "the same code is not the same program". Not filed.
- **The editing is correct because of stale caches.** It changes bonds,
  recomputes nothing, writes SMILES and reads it back: an oxygen with a
  new bond is written as the hydroxyl it was and read back as an ether.
  A cleaner rewrite would have been a different predictor. The C++ keeps
  upstream's lines in upstream's order and says why.
- **Two lookups in the enumeration can never match.** A two-number bond is
  looked up in a list of four-number proposals (the valence check never
  gives an atom its bond back), and a bond *type index* is compared with a
  bond *order* (an untouched aromatic bond is always "changed"). Both are
  reproduced; the models were trained through the same code, so fixing
  either would change what they were trained to rank. Candidates for
  upstream, as questions more than bugs.
- **A reactant is removed from the products by its spelling**, so the same
  request spelled two ways gets lists of different lengths. Also a
  candidate.
- **Symmetry makes exact ties, and a tie at a cut makes upstream's own
  answer arbitrary.** Benzene's carbons, a tetrazole's nitrogens. Three
  comparisons in a row were "refuted" by ties before the comparison
  learned to judge a product list as a distribution, and the last one
  (one request of 646) only went when the port measured how much room
  each cut had and showed that eight proposals scored alike across the
  cut at sixteen. The lesson repeats from the search: equality of floats
  is not on offer, and what is has to be said in the claim.
- **The model was not the slow part to write, and was the slow part to
  run.** Without SIMD the ranker's inner loop ran ten times slower in WASM
  than natively. One function compiled with it brought a prediction to
  about half a second, which is upstream's own speed.
- **A module with its own RDKit cost 64 MB, not a library.** The linker
  keeps what the module calls: 1.2 MB of code. The memory is Emscripten's
  initial heap.

## 6k. The third model, and a decision made on two things that were not so (2026-12-12)

The refusal on the bar this time was `POST
/api/tree-search/expand-one/call-async: not in this build: the
request.return_reacting_atoms`, seen by the user on the live site.
`docs/equivalence/atom_map_rxnmapper.md` has what followed. What is worth a
paragraph:

- **The decision not to port it rested on two guesses.** "An ALBERT
  transformer behind a pip package that fetches its own weights", "the
  weights' terms are unread", "the item likeliest to miss the date". Read:
  the weights are inside the wheel, 3 MB, and the wheel is MIT. Nothing is
  fetched. The model is one shared layer applied twelve times, of which
  one head of one layer is read. It was ported in one sitting, most of it reading.
  The lesson is the plan's own, applied late: phase 4 was "six models"
  until the modules were read and it was two.
- **A tokenizer that works by an accident of `hasattr`.** `transformers`
  lower-cases the text when `hasattr(self, "do_lower_case")` and it is
  true; `BertTokenizer` defaults it to true. `SmilesTokenizer` subclasses
  it and would feed the network `cco`, except that in 4.46.3 the attribute
  is a property that reads the basic tokenizer's, RXNMapper replaces the
  basic tokenizer with its own, which has none, the property raises
  `AttributeError`, and `hasattr` says false. Nothing in rxnmapper asks for
  that. Upstream's Dockerfile pins neither `transformers` nor
  rxn-chem-utils, so which release is underneath is whatever pip resolved
  on the day of the build. **A candidate for an issue upstream, and
  rxnmapper's rather than ASKCOS's**; not filed.
- **Two RDKits read one numbering.** The mapper (RDKit 2020.09.5) numbers
  the product's atoms in the order it writes them. `expand_one` (RDKit
  2022.09.5) turns the numbers back into the target's atoms with its own
  `_smilesAtomOutputOrder`. It works where the two releases order a
  molecule alike. On 287 reactions they did for every target, and did not
  for one reactant, which shows only as a spelling. Where they differ for
  a target, upstream highlights the wrong atoms and nothing says so. The
  port has one RDKit for both and cannot have the fault; it also cannot
  reproduce it. **A candidate for an issue upstream**; not filed, and not
  yet seen to happen.
- **An allowance that swallowed a broken build.** The one spelling
  difference needed an allowance, and the first one written was "the same
  compounds carrying the same set of numbers". Run against a build with
  the neighbour multiplier at 1, it passed 67 different mappings as
  respellings. The project's rule that every allowance has a perturbation
  aimed at it is what found this, the same day. It is now both sides
  read and written by one RDKit and compared as strings.
- **Converted this time, where the last four were ported.** The other
  models were dense layers whose surroundings were the work. This one is a
  transformer, and what is around it is small; ONNX Runtime Web was
  already in the page for the template sets. 20 ms a reaction on one
  thread under node. The conversion does not import `transformers`:
  nixpkgs has version 5, and the network written out in forty lines of
  PyTorch is easier to hold to the checkpoint than a library two major
  versions from upstream's.
- **A local stand-in for upstream that the tooling would not run.** The
  first attempt at a reference was the wheels from PyPI on a Nix Python,
  run from a scratch directory; the agent's own permission check refused
  to execute downloaded packages there. What was used instead is better:
  the module's own conda environment, which the upstream stack had already
  resolved, through `upstream-python-rxnmapper`. It is upstream's
  `transformers`, which is the one fact that mattered.
- **`write` is taken.** A C++ function of that name in an Emscripten
  module collides with `unistd.h`'s through embind's template deduction,
  and the error is "couldn't infer template argument".

## 7. Open, as of this date

- Thirty seconds of search on a slow machine: how many iterations, and
  whether it finds routes.
- Reaxys's precedent counts in a public bucket: derived counts by hash,
  terms not stated. The user's call, as `reaxys` itself was.
- Memory with Reaxys's counts loaded (148 MB in the engine's worker).

- A link that names somebody else's manifest, followed in a browser.

- **Fermenter timings before 2026-12-08 are about seven times too slow.**
  The host's CPU was held at 500 MHz, since an unknown date. The same
  experiment after it was fixed (run 98 against run 95, same answers and
  digest): the Tree Builder 69 s where it was 478 s, One Step 5.2 s where
  it was 36.7 s. Which earlier runs were throttled is not known; every
  time in `docs/equivalence/` taken on the fermenter wants taking again
  before it is quoted. Agreement results are not affected.

- The real hosts: GitHub Pages and a bucket. Caching, compression, CORS
  and limits there are unobserved.
- Which sets may sit in a public bucket: `reaxys` is CC BY-NC, `bkms`'s
  terms are reported and not read, the vendors' catalogues are mirrored as upstream's instance has them, by the user's decision of 2026-12-09.
- Opening with the app's host gone too (the runtime's files are not in the
  service worker's cache).

- `reaxys` in a tab held to node, and with its own historian in the seed.
- Which of MIT's deployment or the request accounts for the 176th
  precursor of paracetamol.

- Why upstream's Retro\* raised on 55 of 155 crossing searches (the port
  refused the same 55).
- Stage 1 (`expand_one` live) has not been re-run since deadlines were
  removed and the tie order matched; its page still reports run 61.
- Retro\* has not been put to upstream's stack end to end.
- An unexplained "Connection error" on one target in run 64.
- Why the tab is 3% faster than node on the same searches.
- Retro\* in a tab on the fermenter; it has only run in a laptop's Chrome.
- The state file's size: 3.7 MB a search at 30 iterations.
- The 93 s laptop search under a debugger-attached tab (5c).
- A merge of a loaded file into a page with its own work, on the fermenter.
- The fetch-failure signs in `stages.FETCH_FAILURES` are a guess.

- The atom mapper against the running service on x86: the steps are in
  `routes.py` and have not been run.
- Whether a bare visit should have the atom mapper ticked: it is 3 MB and
  upstream's default asks for it, and every other module is off unless
  chosen. The user's call.
- A target RDKit 2020.09.5 and 2022.09.5 order differently, where
  upstream's highlight would be of the wrong atoms.
- The atom mapper's memory in a browser with ONNX Runtime's included,
  and the highlight seen in the frontend: the hosted site could not be
  driven on the laptop on 2026-12-12 (`browser-hosted` fails at the first
  screen, from the commit before the mapper too; the disk was 98% full
  and that was not shown to be why).
- A saved one step shown in a browser without the mapper: refused, where
  it might be shown without its highlight.
