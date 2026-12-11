# `context_recommender`, the v1 model

**Headline: RESULT_HEADLINE**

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
- **The count asked for is a Python slice.** `n_conditions: -1` is all but
  the last of the eighteen.
- **The solvent scores are read by splitting lines on commas.** One
  solvent's name has a comma in it, so it is kept under half its name and
  never matched. A solvent the file lists with no score is scored 7; one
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

RESULT_BOUND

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

RESULT_PAGE

## What a second worker costs

PLAN.md left this to be measured on the first port.

RESULT_COST

## What is not covered

- **The v2 models and QUARC**, which are not ported.
- **Reactions the model was trained for, at scale.** The corpus is 27
  reactions written by hand and 287 of biochemistry. A set of a few
  thousand literature reactions would say more about near-ties.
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
