# `context_recommender`, the v1 model

**Headline: over 310 reactions, upstream's own service and the port name
the same eighteen conditions in the same order: solvents, reagents,
catalyst, the solvents' score and which is best. Every temperature is
within 1.5e-4 of a degree and every score within 3.3e-5 of upstream's. The
four requests upstream fails, the port fails.** The first claim is the one
that matters: each name is a decision between floats, and a chemist reads
the names.

This is the model behind upstream's `/api/context-recommender/v1/` routes,
and the first of those is what its frontend's Condition Recommendation tab
asks. Before this the tab's request was refused as not in this build.

It is also the first module ported under the rule PLAN.md's phase 8 sets
for every port from here: a worker of its own, listed in the manifest and
named in the profile, nothing kept that the page cannot rebuild. What that
cost is at the end of this page.

## What replaces what

| Upstream | In the tab |
|---|---|
| `app/v1/services/predictor.py`: a Keras 2.0.2 model (155 MB of weights, fetched by `scripts/download_trained_models.sh`), served under TensorFlow 2.7 by FastAPI | a Rust crate (`modules/context_recommender`) compiled to WASM; the build writes the HDF5 file's arrays out unchanged |
| the fingerprints: each side of the reaction parsed, atom maps cleared, written once, read back; RDKit Morgan, radius 2, **16384** bits, chirality on, features off; the model takes the product's and the product's less the reactants' | the WASM chemistry module (`unmappedSmiles`, `morganBits`), in the runtime's worker |
| the gateway's two wrappers, `default_uncleaned.py` and `default_cleaned.py`, and Celery for `call-async` | `web/runtime/context.mjs`: the same two request shapes, the same response, and the page's own task queue |
| the label dictionaries (five pickles) and `ehs_solvent_scores.csv` | `meta.json`, beside the weights: the labels as lists, and the solvent scores as upstream's loader reads the file |

**Ported, whole, and here the reason is stronger than fast_filter's.** The
network is twenty-four dense layers, but upstream does not run it once. It
cuts it into seven pieces and calls them 51 times a reaction:

```text
  trunk = relu(relu([pfp, pfp - rfp] @ fp_transform1) @ fp_transform2)
  for each head in c1, s1, s2, r1, r2 (catalyst, two solvents, two reagents):
      p = softmax(tanh(relu([trunk, chosen...] @ h1) @ h2) @ out)
      for each of the head's top k of p:
          chosen += relu(onehot @ dense)
  T = relu([trunk, all five chosen] @ T_h1) @ T
```

with k = 2, 3, 1, 3, 1: eighteen combinations a reaction, each scored by
the product of its five probabilities, then ranked. An exported graph
would carry the layers and none of that.

**Not here: the v2 models.** `/v2/condition/FP`, `/v2/condition/GRAPH` and
the two `/v2/predict` routes are other networks with other weights (one a
graph network). They stay refused by name. So does `context_quarc`, the
frontend's other choice on the same tab.

## What upstream does that a reader would not guess

Each is reproduced, and marked `UPSTREAM QUIRK` in the crate.

- **Two combinations that score exactly alike are an error.** The ranking
  asks `scipy.stats.rankdata` for ranks and looks for the whole numbers 1
  to 18 among them. Tied scores share a fractional rank, the lookup raises,
  the model answers `[[]]`, the route cannot unpack that, and the service
  answers 500. Not met in any reaction asked here.
- **Anything that goes wrong is a 500**, with no reason: a string that is
  not `reactants>agents>product`, a side RDKit cannot read. The port fails
  the same requests and says why.
- **The count asked for is a Python slice, and the uncleaned route takes
  it twice.** The list is cut to the count, and what is handed on to be
  scored for its solvents is cut to the count again. For a count of zero or
  more that changes nothing. For `n_conditions: -1` it is sixteen
  conditions beside seventeen scores. The port first read it as seventeen
  of each; upstream said otherwise (run 130). The cleaned route cuts once.
- **The solvent scores are read by splitting lines on commas.** One row's
  name has a comma in it (`"Reaxys Name DMF (N,N-dimethylformamide)"`), so
  it is kept under the half before the comma and never matched. A solvent the file lists with no score is scored 7; one
  the file does not list has no score. A mixture is the mean of the parts
  that have one.
- **"Nothing" is a label.** Each head's first output is the empty string,
  and the most likely catalyst for most reactions is that. The frontend
  shows it as "None".
- **A label may be a name and not a structure** ("Reaxys Name ..."), which
  `with_smiles` drops.
- **The cleaned route requires `reagents` and does not read them.**

## The claims, in the order they are judged

1. **Arithmetic**: given the same fingerprints, the port's eighteen
   combinations are the transcription's, choice for choice and in order,
   with the temperatures and scores within tolerance.
2. **Answered**: both arms answer a reaction or both fail it.
3. **Conditions**: the same solvents, reagents and catalyst, the same
   solvent score and the same mark on the best, position for position.
   **This is the claim that matters**: each is a decision, and a chemist
   reads the names.
4. **Cleaned**: the other route names the same.
5. **Numbers**: where the names agree, every temperature and score within
   tolerance.

## The bound, and why it is that size

Run 132, on x86_64 at `d94f53b` (and run 126 at `28fa82b` before it, with
the same figures), over the 314 requests of
`corpus/context_recommender.txt` and `corpus/fast_filter.txt`, all eighteen
combinations asked of each:

| Compared | answered | conditions named, in order | worst score (relative) | worst temperature |
|---|---|---|---|---|
| the port's arithmetic against the numpy transcription (60 probes, native) | | 1080 of 1080 | 2.5e-5 | 1.2e-4 degrees |
| the same under wasm, x86_64 | | 1080 of 1080 | 3.1e-5 | 1.2e-4 degrees |
| **upstream's service against the port** | 310 by both, 4 failed by both | **5580 of 5580**, and the cleaned route's the same | **3.3e-5** | **1.5e-4 degrees** |

The tolerances the check enforces are 2e-4 on a score and 1e-2 of a degree.

**Why not exact.** The network is f32. TensorFlow 2.7 sums a dense layer
through Eigen, which blocks and vectorises as it sees fit; the port adds
the terms in the order of their inputs. A score is the product of five
softmax outputs, each of which has an `exp` in it, and Eigen's `exp` is its
own polynomial. So the last digits differ and nothing can be done about it
from either side.

**How much room the order had.** A difference of 3.3e-5 could put two
conditions the other way round only where their scores are closer than
that. The nearest two adjacent scores in any of upstream's 310 answers are
**1.47e-4** apart, relatively: four times the worst difference. So the
order agreed with room, and not much of it. A corpus of thousands would
meet a pair close enough to swap, and that swap would be upstream's own
rounding as much as the port's.

**The four that fail** are the four written to: `CCO` (no reaction), a
string with two `>>`, unreadable reactants, an unreadable product.
Upstream's service answers each 500. Two more that look as if they should
fail do not, on either side: a reaction with no reactants and one with no
product are each a molecule of no atoms, and the network answers them
(209 and 251 degrees, with hydrogen).

**The fingerprints** are not compared directly, because upstream's service
never returns one. They are compared by what follows from them: a bit that
differed would move a 16384-wide input and the names with it. The models'
RDKit here is 2021.03.5 and upstream's on the fermenter is 2020.09.5, as
for fast_filter and template relevance ([chemistry.md](chemistry.md)).

## The gateway's wrapper

Run 126 and 132 ask the module's own port. What a frontend asks is the
gateway's wrapper over it, and that is `gateway_routes_match`'s
([routes.md](routes.md)): run 131, twenty steps for these two routes, all
the same. Four reactions (a Suzuki coupling, an amide from an acid
chloride, an esterification with its atoms mapped and an agent written in,
a reduction that makes a stereocentre), the defaults, camelCase, counts of
-1, -5 and 0, both routes, and the requests each side refuses: 422 for a
missing or an unknown field, 500 for what is not a reaction.

**Run 130 refuted this first.** With `n_conditions: -1` upstream answered
sixteen conditions and the port seventeen. The port had read upstream's
slice as taken once; it is taken twice. Fixed in the crate, with the case
in its tests, the build's gateway check and the route steps.

## Why the check can fail

- `comparison_works` runs before either arm: an arm against itself must
  confirm; another reagent must refute, as a condition; a moved temperature
  must refute the numbers and leave the conditions; an arm that failed
  where the other answered must refute; two arms that answered nothing must
  not confirm conditions.
- The crate's tests build a model small enough to predict and break it: a
  layer of the wrong shape, weights of the wrong size, labels that do not
  fit a head, a bit past the width, every weight zero (a tie, which is an
  error).
- The conversion refuses a `model.json` that is not this network, and a
  probe set whose first conditions are fewer than five different ones: a
  model that answers one thing for everything would otherwise pass.

## In a page

| | |
|---|---|
| how it is had | a dataset of kind `module` in the manifest, named `context_recommender` as upstream names it. A profile's `modules` names it; a bare visit does not, so its 155 MB is not fetched |
| not chosen | a request for conditions is refused, 422, naming the module, its size and its terms, and saying where to allow it. The amnesic view's Datasets panel allows it, and it is then fetched when first asked |
| where it runs | a worker of its own, started by the first request that needs it. It holds the model and no chemistry: a reaction's fingerprints are made by the runtime's worker, which has RDKit already |
| unloading | the amnesic view ends the worker. The next request starts it again from what the browser kept, with no host asked |
| what is not kept | answers. A condition asked for is worked out again when asked again; a session file does not hold it |

In a laptop's Brave, 2026-12-11, the site served as a public host serves it
(`nix run .#browser-hosted`):

| | |
|---|---|
| a bare visit, asked for conditions | 422: "the module context_recommender was not chosen for this session (a 155 MB download; its terms: MIT ...); allow it in the amnesic view before asking it anything" |
| by a link whose profile names the module | fetched on the first screen with the rest, 390 MB in all where a bare visit is 236 MB |
| a Suzuki coupling, asked as the frontend's tab asks (a task, polled), both hosts stopped | 10 conditions in **104 ms**, the worker's start and 155 MB read from the browser's store included; 52 ms asked again. The first: potassium carbonate in ethanol and water at 54 degrees |
| the worker ended, and asked again | the same answer in 103 ms, no host asked |
| a request that is not a reaction | a failed task, and the bar says why |
| the frontend's own tab, looked at in Chrome | the reaction arrives by the Tree Builder's own link (`/forward?tab=context&rxnsmiles=...`), and the tab fills: ten rows, structures drawn, the solvent scores marked |

On the fermenter, in headless Chromium (run 128, `hosted_site`, at
`e77b31f`; all twelve of that experiment's claims confirmed): the same
refusal on a bare visit, 390 MB fetched by the link, the same first
condition, 388 ms for the first answer with the worker's start and the
weights read from the browser included, 51 ms asked again, 355 ms after
the worker was ended, no host asked. The commits after that run change
what it does not read: a negative count, and the comparison's own client.

## What a second worker costs

PLAN.md left this to be measured on the first port.

| | |
|---|---|
| the worker's WASM memory with the model loaded | **156.3 MB** (156,303,360 bytes, as the worker reports it), for 154.7 MB of weights. The floats are handed over once and kept as that one block; a copy a layer would have doubled it |
| its code | 232 KB of WASM and 13 KB of JavaScript |
| a second RDKit | none. The worker holds no chemistry. A reaction's two fingerprints are made by the runtime's worker and handed over as lists of bits, about a hundred numbers each |
| starting it | 104 ms from the request to the answer on a laptop, of which reading the weights from the browser's store is 55 ms |
| ending it | the memory goes back to the browser; the next request pays the 104 ms again |

So the answer to the plan's question, for this module: a worker of its own
costs its model and almost nothing else, provided it asks the worker that
already has the chemistry for what needs chemistry. That is the shape to
repeat. A module whose own code needs RDKit throughout (the atom mappers,
the selectivity models) cannot be split this way, and the question stays
open for those.

The worker's JavaScript heap is not in the figure, and the hosted page
cannot ask the browser for it (see "What is not covered").

## What is not covered

- **The v2 models and QUARC**, which are not ported.
- **Reactions the model was trained for, at scale.** The corpus is 27
  reactions written by hand and 287 of biochemistry. A set of a few
  thousand literature reactions would say more about near-ties.
- **`call-async` against upstream.** The stack runs no Celery, so
  upstream is asked synchronously, as for every other route. The port's
  task is checked under node and driven in a browser.
- **A tie.** Upstream's failure on two equal scores is reproduced from its
  source and met by neither arm.
- **Two equal probabilities within one head's first three.** numpy's sort
  is not stable, so which it would take is not said by its interface.
- **The frontend's "Get reaction score" and "Predict with conditions"**
  beside each condition: they ask the forward predictor, which is not
  ported, and are refused by name.
- **A session file**: conditions are not saved in one.
- **Memory by the browser's own measure.** The figure is the module's WASM
  memory as its worker reports it; the hosted page is not cross-origin
  isolated, so `measureUserAgentSpecificMemory` is not to be had there.
- **Firefox and Safari.**

## How to re-run it

```
nix flake check
nix run .#context-recommender-run -- corpus/context_recommender.txt answers.json 18
nix run ./verify# -- experiment run askcos verify/experiments/context_recommender_matches.py
nix run ./verify# -- experiment run askcos verify/experiments/gateway_routes_match.py
nix run ./verify# -- experiment run askcos verify/experiments/hosted_site.py
```
