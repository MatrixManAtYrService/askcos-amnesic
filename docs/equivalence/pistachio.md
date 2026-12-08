# A second template set: `pistachio`

> **Times.** Any time on this page taken on the fermenter before 2026-12-08
> is slow by about seven times: its CPU was held at 500 MHz
> ([the index](README.md#times-taken-on-the-fermenter) says what was
> measured). Laptop times and every agreement result stand.

**Headline: the orchestration and both planners agree with upstream exactly,
as they did for `bkms_metabolic`. The template model's scores are within
5.2e-4, not 1e-4, and that difference moves the cumulative-probability cut:
in 6 of 48 searches upstream applied templates the port did not, and in 2
of those it found routes the port did not (6 of 927). The set takes 4.4 GB
in a tab, so the page will not load it until its user allows it.**

`bkms_metabolic` is enzymatic chemistry only. `pistachio` is upstream's
general set: 219,536 templates against 7,984. Nothing was ported for it;
the same pipeline was run with another name.

## What replaces what

| Upstream | Here |
|---|---|
| `pistachio.mar`, 801 MB, a TorchScript archive | `model.onnx`, 908 MB, by the conversion in [inference.md](inference.md); one output layer of 219,536 by 1,024 floats is 899 MB of it |
| 219,536 templates in Mongo | `templates.jsonl`, 94 MB |
| a model server holding every set | `model/<name>/` on the site; a set is fetched when a question first names it (`assembleLazily` in `web/runtime/assemble.mjs`) |

## The claims

x86_64, upstream's own stack serving both sets, the real catalogue, commit
`bd18d77`.

**One step (run 81), 76 molecules.**

| | Result |
|---|---|
| over upstream's recorded leaf answers: the same precursors, order, properties and ranks | ✅ 923 outcomes over 75 molecules; 1,846 scores, worst 4.1e-16 relative |
| live: the same precursors survive, in the same order | ✅ 921 precursor sets, 75 of 75 molecules; 2 set aside as the tail of one arm's answer |
| live: canonical SMILES, prices, weights, ring counts | ✅ identical |
| live: plausibility, SCScore | ✅ within 3.1e-6 and 6.2e-7 |
| live: the template model's scores within 1e-4 | ❌ 20 of 2,029 results outside it, worst 5.2e-4 |

**A search (run 82), 12 targets at 5, 10, 20 and 30 iterations.**

| | Result |
|---|---|
| upstream's planner over the port's expansions, MCTS | ✅ 1,200 of 1,200 searches agree on every lens; no score difference |
| the same, Retro\* | ✅ 100 of 100 |
| end to end, nothing shared: the same chemicals and reactions | 42 of 48 searches; in the other 6 (two targets) upstream explored 1 to 4 chemicals the port did not, and never the reverse |
| end to end: the same routes | 42 of the 44 that found one; 921 of 927 routes in both, 6 only upstream's, all for paracetamol at 20 and 30 iterations |

## The bound, and why it is wider here

The conversion to ONNX was measured at 9.2e-4 on logits for this model and
6.3e-5 for `bkms_metabolic`. The final layer sums 1,024 products for each
of 219,536 outputs and the softmax sums all of those; the two runtimes
accumulate in different orders. No precursor changed place in run 81.

**Where it shows.** A request applies templates in rank order until their
probabilities sum to 0.999. At that depth each template is worth about
5e-7, so a difference of 1e-4 in the leading scores moves the cut by
hundreds of ranks. Asked directly for one molecule of the differing search
(`COc1ccc(COc2cc(F)c(N)c(Cl)c2)cc1`, 1,000 templates, 0.999), upstream
applied templates to rank 972 and returned 215 precursors; the port
returned 181 of the same and no other. Three more: 18 and 18, 20 and 20,
77 and 70. Every precursor only upstream has scores below 1.1e-5.

Category: rounding, amplified by the cut. It is not a tie and not the
planner. It was one-sided in everything measured (the port stops sooner),
which is not explained.

The experiment now holds this set to 1e-3 and every other to 1e-4
(`live.retro_tolerance`). Run 89, at that bound: every live claim
confirmed, 2,029 results compared, worst 5.63e-4. Run 81's worst was
5.2e-4 over the same molecules, so the figure itself moves between runs
by a few parts in 1e-5.

## What it costs a tab

Headless Chromium on a laptop, one step of ibuprofen at 1,000 templates,
`performance.measureUserAgentSpecificMemory()`:

| | download | whole page |
|---|---|---|
| `bkms_metabolic` | 168 MB | 1.15 GB |
| `pistachio` | 1.0 GB | 4.41 GB |

Under node the session keeps 1.3 to 1.9 GB for the 0.9 GB file whatever the
optimisation level and whether or not the weights are a separate file. The
template rows are kept as text and read when applied: 199 MB where they
were 735 MB held read, the same bytes out. Why a tab is about 1.8 GB above
node is not known. Loading: model bytes 1.5 s, session 1.3 s, templates
0.9 s, served from the same machine.

**The guard.** `model/sets.json` carries each set's download and measured
memory. A set at 2 GB or more is refused by name, with its cost, until
allowed in the amnesic view's Datasets panel. Allowing first asks the
browser for one WASM memory of twice the download and one buffer of the
download, writes nothing, and lets them go; a browser that refuses is
reported and nothing is fetched. Allowing is forgotten on reload. A search
already in the session replays without it.

**What the user is told.** Upstream's frontend shows a refused expansion as
"No precursor found", for paracetamol as for anything. So the shell says a
refusal's reason on its bar, over either view, until a request of the same
path is answered, and the amnesic view lists what was refused and why.
Driven in headless Chromium with pistachio in the frontend's saved
settings: One Step, the 422, the reason on the bar; allowed; One Step
again, answered, the bar back to "ready".

## In a tab, held to node (run 85)

x86_64, headless Chromium, 12 targets at 30 iterations, MCTS, commit
`40488f8`: all 12 searches have the same answer in the tab as under node,
by content hash, and the tab's state file (12 searches, 111 expansions)
replays with the crates alone to the tab's digest `751d7657cd6f`.

## Why the checks can fail

- Run 81's live arm did refute the score bound, above.
- Run 82's planner claims carry their own teeth: 12 deliberately broken
  comparisons were each refuted.
- The guard: asked for pistachio before allowing, the page answered 422
  and had loaded nothing but the replay part.

## What is not covered

- **The probe refusing in a browser.** Chromium on a laptop grants both
  blocks. The buffer half may never refuse: node granted 10 TB. No phone
  and no Safari was tried.
- **The guard under node.** Choosing pistachio by the frontend's settings
  panel itself: the drive wrote the frontend's saved settings.
- A search with pistachio through the frontend; any browser but Chromium.
- The runtime's peak memory while loading; a machine with 8 GB.
- The licence, recorded as "free use (reported)" and not confirmed.
- `pistachio_ringbreaker`, `reaxys_biocatalysis`. (`reaxys` has its own
  page, [reaxys.md](reaxys.md).)

## How to re-run it

```
nix run ./verify# -- experiment run askcos verify/experiments/expand_one_matches.py --param model=pistachio --param profile=pistachio
nix run ./verify# -- experiment run askcos verify/experiments/search_live_matches.py --param model=pistachio --param profile=pistachio
nix run .#amnesic-site     # then /amnesic/, the amnesic view, Datasets
```
