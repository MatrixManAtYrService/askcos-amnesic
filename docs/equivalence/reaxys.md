# Upstream's default template set: `reaxys`

> **Times.** Any time on this page taken on the fermenter before 2026-12-08
> is slow by about seven times: its CPU was held at 500 MHz
> ([the index](README.md#times-taken-on-the-fermenter) says what was
> measured). Laptop times and every agreement result stand.

**Headline: with `reaxys`, the port agrees with upstream's own stack on
everything compared. One step: the same 977 precursor sets in the same
order for 75 of 75 molecules, nothing set aside, the template model's
scores within 1.7e-5. A search: the same chemicals, reactions and routes
in 48 of 48 searches, 2,603 of 2,603 routes. It takes 1.45 GB in a tab,
under the guard, so it loads without asking.**

`reaxys` is the set a guest at askcos.mit.edu starts with. It has 163,723
templates against `bkms_metabolic`'s 7,984 and `pistachio`'s 219,536.
Nothing was ported for it; the same pipeline was run with another name.
Its licence is CC BY-NC 4.0, so it is not in the default bundle
(`bundle = false` in `nix/weights/default.nix`); how a visitor comes to
have it is the plan's "A link that builds a local world".

## What replaces what

| Upstream | Here |
|---|---|
| `reaxys.mar`, 218 MB, a TorchScript archive | `model.onnx`, 201 MB, by the conversion in [inference.md](inference.md) |
| 163,723 templates in Mongo (`retro.templates.reaxys.json.gz`, 36 MB) | `templates.jsonl`, 57 MB |
| a model server holding every set | `model/reaxys/` on the site, fetched when a question first names it |

## The claims

x86_64, upstream's own stack serving `bkms_metabolic`, `pistachio` and
`reaxys`, the real catalogue, commit `01d0e89`. The template model's bound
is the default, 1e-4, not the 1e-3 `pistachio` needed.

**One step (run 91), 76 molecules.** One is skipped as in every run of this
experiment (`[CH3:1][C:2](=[O:3])[OH:4]`, atom-mapped input), leaving 75.

| | Result |
|---|---|
| over upstream's recorded leaf answers: the same precursors, order, properties and ranks | ✅ 977 outcomes over 75 molecules; 1,954 scores, worst 3.6e-16 relative |
| live: the same precursors survive, in the same order | ✅ 977 precursor sets, 75 of 75 molecules; none set aside, no order differing even among ties |
| live: canonical SMILES, prices, weights, ring counts | ✅ identical (1,933 SMILES, 1,026 prices) |
| live: plausibility, SCScore | ✅ within 2.2e-6 and 7.2e-7 |
| live: the template model's scores within 1e-4 | ✅ 1,858 results compared, worst 1.7e-5 |

**A search (run 92), 12 targets at 5, 10, 20 and 30 iterations.**

| | Result |
|---|---|
| upstream's planner over the port's expansions, MCTS | ✅ 1,200 of 1,200 searches agree on every lens |
| the same, Retro\* | ✅ 100 of 100 |
| end to end, nothing shared: the same chemicals and reactions | ✅ 48 of 48 searches; none only upstream's, none only the port's |
| end to end: the same routes | ✅ 48 of 48, all of which found one; 2,603 of 2,603 routes in both |

## The bound, and why it holds here where `pistachio`'s did not

The conversion to ONNX was measured at 7.6e-5 on logits for this model
(6.3e-5 for `bkms_metabolic`, 9.2e-4 for `pistachio`). After the softmax
the worst score difference seen was 1.7e-5.

`pistachio`'s 5.2e-4 moved the cumulative-probability cut, and upstream
applied templates the port did not. Here the cut did not move in anything
measured: no precursor is in one arm and not the other, at one step or in
a search. That is an observation over 75 molecules and 48 searches, not a
proof that it cannot. The same run says how close it is: with the port's
expansions perturbed by 1e-4, which is the bound and six times what was
measured, upstream's planner found different routes at 2 of 240 MCTS
budgets and 3 of 20 Retro\* budgets.

## A guest session at MIT gave one more precursor

[guest.md](guest.md) records one step of paracetamol at askcos.mit.edu
returning 176 precursors and this build 175, the missing one at model rank
176 with a score of 4.0e-6. Against the stack built here from upstream's
pinned sources there is no such difference. So that one is between MIT's
deployment and the pinned stack, or between the two requests as sent, and
not between the pinned stack and the port. It was not run down.

## What it costs a tab

Headless Brave on a laptop, one step of ibuprofen at 1,000 templates,
`performance.measureUserAgentSpecificMemory()`:

| | download | whole page |
|---|---|---|
| `bkms_metabolic` | 168 MB | 1.14 GB (1.15 on record) |
| `reaxys` | 258 MB | 1.45 GB |
| `pistachio` | 1.0 GB | 4.41 GB (on record) |

181 precursors in 2.4 s, the set's fetch from the same machine included.
`model/sets.json` carries 1.45 GB for it, under the 2 GB guard. Under node
on the fermenter, loading took 0.5 s for the model bytes, 4.9 s for the
session and 6.3 s for the templates.

## Why the checks can fail

- The same experiments refuted `pistachio`'s score bound at 1e-4 (run 81).
- Run 91's comparison was checked against altered recordings first: a
  moved property and a reordering were each refuted.
- Run 92's planner claims carry their own teeth: 13 deliberately broken
  comparisons were each refuted.

## What is not covered

- **In a browser, against upstream.** Both runs are under node. A tab is
  held to node for `bkms_metabolic` ([tab_search.md](tab_search.md)) and
  `pistachio`; for `reaxys` a tab was only measured and looked at.
- A search with `reaxys` through the frontend; any browser but Chromium's
  family; a machine with 8 GB.
- Precedent counts. The seed profile carries `bkms_metabolic`'s historian,
  so neither arm had `reaxys` precedents to show.
- The one precursor MIT's deployment returned and neither arm here did.
- `reaxys_biocatalysis`, `pistachio_ringbreaker`.
- The licence is taken from upstream's documentation, not from Elsevier.

## How to re-run it

```
nix run ./verify# -- data push askcos --profile reaxys
nix run ./verify# -- experiment run askcos verify/experiments/expand_one_matches.py --param model=reaxys --param profile=reaxys
nix run ./verify# -- experiment run askcos verify/experiments/search_live_matches.py --param model=reaxys --param profile=reaxys
```
