# A search in a browser tab

> **Times.** Any time on this page taken on the fermenter before 2026-12-08
> is slow by about seven times: its CPU was held at 500 MHz
> ([the index](README.md#times-taken-on-the-fermenter) says what was
> measured). Laptop times and every agreement result stand.

**Headline: over 12 targets at 30 iterations, a search in headless Chromium
gave the same answer as the same search under node, 12 of 12, and the state
file the tab saved replays with the ported crates alone to the digest the tab
reported. Nothing differs. The tab was 3% faster than node on the same VM.**

[live_search.md](live_search.md) compares the port's live search, under node,
with upstream's whole stack. This page holds a tab to node, so that page's
result is a result about the tab. Upstream is not asked anything here.

## What replaces what

| Upstream | Here |
|---|---|
| the gateway's routes for a tree search: `POST /api/tree-search/<planner>/call-async`, `GET /api/legacy/celery/task/<id>/` | `web/runtime/gateway.mjs` on `amnesic/dispatch.mjs`, in the page |
| Celery and its result store | `amnesic/jobs.mjs`: one job at a time, in the order asked |
| the worker containers | one web worker (`web/runtime/worker.mjs`), with DuckDB in a worker of its own |
| the results database | `amnesic/state.mjs`: rows of recordings, saved as one file |

The page is asked in upstream's own words: it is sent upstream's `MCTSInput`,
gets a task id, and polls the task until it is complete, as upstream's
frontend does with its gateway. An option the port does not implement is
refused by name with a 422, and a path it does not serve answers 501 "not in
this build".

What runs in the worker is `web/runtime/assemble.mjs`, the file node runs.
The two differ in where bytes come from (`fetch` against a disk read) and in
which DuckDB build they load, and in nothing else.

## The claims

Run 71, x86_64, headless Chromium 158, the real buyables catalogue,
`bkms_metabolic`, `corpus/crossed.txt`, MCTS, 30 iterations, commit
`6a8784b`:

| | What it says | Result |
|---|---|---|
| the state file is a complete answer | every recording in the file the tab saved, replayed with no model, no catalogue and no chemistry loaded, gives the answer the tab said it gave, and the file's digest is the tab's | ✅ 12 searches and 346 expansions, no row differs, digest `2528a5bac53c` on both sides |
| the tab is the node arm | each search's answer has the same content in the tab as under `live-search-run` | ✅ 12 of 12 |

Answers are compared by content: sorted-key JSON, then SHA-256
(`amnesic/digest.mjs`). The planner serialises some maps in hash order, so
two equal answers need not be the same text.

Run 70, the same at 3 iterations, confirmed both as well (12 searches, 35
expansions).

## The bound

There is none. The tab and node run the same WASM, the same ONNX Runtime Web
build on its CPU backend with one thread, and the same weights, so every
float is expected to be the same float, and the comparison is of content
hashes with no tolerance. A single differing bit in any plausibility, score
or price would change a hash.

## What it cost

All on the fermenter's VM, which is about 14 times slower per expansion than
an arm64 laptop.

| Target | Tab, s | Node, s | Chemicals | Routes |
|---|---|---|---|---|
| `CC(=O)Oc1ccccc1C(=O)O` | 233 | 244 | 698 | 13 |
| `NC(=O)c1ccccc1O` | 144 | 150 | 661 | 5 |
| `CC(=O)Nc1ccc(O)cc1` | 170 | 176 | 943 | 13 |
| `COC(=O)c1ccccc1O` | 316 | 326 | 1,814 | 22 |
| `N[C@@H](Cc1ccccc1)C(=O)O` | 208 | 214 | 1,119 | 32 |
| `OC(=O)CCC(=O)O` | 342 | 349 | 1,997 | 44 |
| `O=C(O)c1ccccc1O` | 239 | 251 | 1,036 | 17 |
| `CC(C)C[C@H](N)C(=O)O` | 144 | 150 | 656 | 35 |
| `O=C(O)/C=C/c1ccccc1` | 239 | 247 | 1,339 | 6 |
| `CCOC(=O)CC(C)=O` | 274 | 279 | 1,410 | 200 |
| `NCCc1ccc(O)cc1` | 170 | 175 | 782 | 24 |
| `COc1cc(C=O)ccc1O` | 275 | 284 | 1,604 | 13 |
| **all twelve** | **2,753** | **2,845** | | |

- **A search.** The tab took 97% of node's time, every target a little
  faster. Why was not looked into. The tab's time includes the page polling
  every 250 ms.
- **Where it goes.** As under node: the filter is 1,542 s of the 2,753
  (29,341 asks), the retro model 331 s (360 asks), prices 144 s through
  DuckDB in its own worker against 131 s under node's blocking build.
- **Boot.** 17.4 s cold: DuckDB 6.7 s, the ONNX session 4.1 s, fetching the
  model 2.4 s, the template set 0.5 s, both chemistry modules 0.5 s, the
  seven crates 0.1 s. The page is served from the same machine, so the fetch
  is not a network's.
- **A search asked again.** 0.5 s, answered by replaying the stored
  recording with no live search.
- **The state file.** 44.8 MB for the 12 searches, 3.7 MB each: it holds
  every expansion's full recording as text. At 3 iterations it was 3.7 MB
  for all twelve. Replaying the whole file with the crates alone took 29 s.
- **Memory.** The page's JS heap was 149 MB at the end, as Chromium reports
  it. That figure leaves out the worker and every WASM memory, so it is not
  what the tab holds.

On a laptop in Chrome itself, over a six-row fixture catalogue and three
iterations: boot 5.2 s, an MCTS search 6.8 s, Retro\* 7.0 s.

## Why the check can fail

`nix/live/gateway_check.mjs` (the flake check `live-gateway-check`) runs the
dispatcher, the job queue, the gateway and the state file over a
`MessageChannel` under node, saves, replays, and then edits one recording in
the saved file: the replay reports the row. It also checks that a state file
of another format, version or dataset schema is refused, and that an
unimplemented option is refused by name.

In the experiment, a tab that finishes no search leaves both claims
undecided, and a search the tab failed counts against the second claim.

## What is not covered

- Retro\* in the experiment. It ran in the laptop's Chrome and in the
  gateway check, and was not put through the fermenter run.
- Any browser but Chromium, and any machine but the VM and one laptop.
- A page served over a network, compression, or a cache: the sizes and the
  boot above are for uncompressed files from the same host.
- Memory actually held by the tab.
- Two searches at once. The job queue runs one at a time.
- Upstream's frontend. The page that asks here is a test page speaking the
  frontend's protocol; the frontend itself is stage 4.
- Saving to and loading from a file by a person: the state file is posted
  back to the test server, not written by a file picker.

## How to re-run it

```
nix run ./verify# -- experiment run askcos verify/experiments/tab_search_matches.py
nix run ./verify# -- experiment run askcos verify/experiments/tab_search_matches.py --param budget=3
```

The second is a pre-flight of about ten minutes; the first takes about two
hours. The pieces, on any machine:

```
nix run .#browser-runtime -- answers.json [catalogue.parquet] [cases.jsonl]
nix run .#state-replay -- answers.json.state.json report.json
nix build .#checks.<system>.live-gateway-check
```
