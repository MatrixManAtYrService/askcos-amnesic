# `forward_wldn5`, the forward predictor

**Headline: over 646 requests that upstream's own service answers (336
sets of reactants, both of its trained models), the port ranks the same
product first in every one, gives the same list from top to bottom in 630,
and moves less than a thousandth of the probability in all but one. The
26 requests upstream fails, the port fails.** The one is a symmetric
hydrocarbon in which upstream's own answer is decided by rounding; it is
measured as such and set aside, below.

This is the model behind the gateway's forward controller as the frontend
asks it: the Product Prediction tab, and "Predict with conditions" beside a
recommended condition. Before this both were refused as not in this build.
"Get reaction score" on the same tab asks the fast filter's own route,
which was not served either, and is now.

It is the second module ported under PLAN.md's phase 8 rule, and the first
that is chemistry all the way through. What that cost is near the end.

## What replaces what

| Upstream | In the tab |
|---|---|
| `wln/core`: a TensorFlow SavedModel scoring every pair of atoms five ways (no bond, single, double, triple, aromatic), 1.5 M weights | `modules/forward_wldn5` (Rust, WASM): the same layers, read off the SavedModel's graph node by node |
| `wln/rank`: a second SavedModel scoring each candidate product against the reactants, 3.6 M weights, handed every candidate at once | the same crate; a candidate is scored on its own, so the memory is one molecule's and not 1500 |
| `wln/rank/mol_graph.py`: which sets of proposed bond changes are candidates (connected, valences allowed, 1500 at most) | the same crate, `enumerate` |
| RDKit before the networks (`set_map`, the two `smiles2graph`s' features) and after them (`focus_mol`, `edit_mol_smiles`: each candidate's bond changes written out as molecules) | `nix/chem/forward.cpp`: a WASM module of its own with an RDKit of its own, a transcription call for call |
| `template_free.py`: candidates that wrote the same major product folded together, renormalised, ranked | the same crate, `outcomes` and `evaluate` |
| the gateway's `forward/controller.py` and `forward/wldn5.py`, and Celery for `call-async` | `web/runtime/forward.mjs`: the same request shapes and responses, and the page's own task queue |
| both trained models, `pistachio` and `uspto_500k`, in the module's repository (MIT, by its README) | `weights.bin`, 20 MB for both: the SavedModels' variables without their optimizer's |

**Ported, not converted**, for `fast_filter`'s reasons and one more: the
ranker's input is candidates x atoms x 10 neighbours x 505 floats before
its first layer. A server has room for 1500 copies of a molecule. A tab
does not, and does not need to: nothing in the network crosses from one
candidate to another except the reactants' own labels.

```text
  classifier   h = fatoms.W
               three times: k = sum_nbrs(nei_atom(h_nbr) * nei_bond(f_bond)) * self(h)
                            h = relu(label([h, sum_nbrs relu(label_nei([h_nbr, f_bond]))]))
               pair_ij  = k_i + k_j
               ctx_i    = sum_j sigmoid(att_score(relu(att_atom(pair_ij) + att_bin(bin_ij)))) * k_j
               score_ij = score(relu(pair_atom(pair_ij) + pair_bin(bin_ij) + pair_ctx(ctx_i + ctx_j)))
  ranker       h = fatoms.W, then three times
                            h = relu(label([h, sum_nbrs relu(label_nei([h_nbr, f_bond]))]))
               for a candidate c, with d = h_c - h_reactants over c's own graph:
                            g = sum_atoms relu(diff([d, sum_nbrs relu(diff_nei([d_nbr, f_bond]))]))
                            score_c = score(relu(hidden(g))) + the classifier's scores of c's bonds
```

## What upstream does that a reader would not guess

Each is reproduced, and marked `UPSTREAM QUIRK` where it is.

- **The product editing reads a bond it has freed.** `edit_mol_smiles`
  removes a bond from the molecule and then asks the removed bond its
  type, twice, to decide two special cases: a bond lost on an aromatic
  nitrogen, and a C=O lost beside an aromatic NH. The bond has been
  deleted by then. What the question answers is whatever the allocator
  left in that memory. With glibc, which leaves freed memory alone, it is
  the type the bond had and the special cases run. With an allocator that
  zeroes what it frees (macOS since 13) it is no type, and they never do.
  So the same code gives a pyridone O-alkylated as a methoxypyridine on
  Linux and as nothing on a Mac. The port can do either
  (`removedReadsAsItWas`); the page does what Linux does, because that is
  where upstream runs, and the fermenter says it is right: read the other
  way the port differs from upstream's service in 88 requests of 646.
- **The editing works on a molecule with stale valences, on purpose or
  not.** It changes bonds without recomputing anything, writes the result
  as SMILES and reads it back. An oxygen just given a second bond is
  written as the hydroxyl it was computed as, and read back is an ether; a
  bromine just cut off is written bare, read back as HBr, and made bromide
  by a cleaning reaction. None of that is stated. It is what RDKit's calls
  do in that order, which is why the C++ keeps upstream's order line for
  line.
- **The valence check never counts the bonds an atom has.** The enumeration
  means to give an atom back the valence of a reactant bond a proposed
  change replaces. It looks the bond (two numbers) up in the list of
  proposed changes (four numbers each), so it never finds one.
- **A bond type is compared with a bond order.** Which of a candidate's
  bonds are changes is decided by comparing the reactants' bond *type
  index* (aromatic is 4) with the candidate's bond *order* (aromatic is
  1.5). An aromatic bond a candidate leaves alone is therefore written as a
  change to aromatic. It changes nothing in the molecule, and it does
  decide which of the reactants the editing is handed.
- **Fewer than four atoms is an error.** The classifier's eighty best
  scores are asked for whatever it scored; three atoms are 45.
- **A reactant is dropped by its spelling.** The service removes, from each
  candidate, the molecules the request named, comparing canonical SMILES
  with the request's own text. So `CC(=O)O.OCC` and `CCO.CC(=O)O` are
  answered with lists of different lengths (41 and 42 products here).
- **Any failure is a body that says 500 under a status that says 200**, and
  with several reactants in one request the status is the last one's: a
  failure and then an answer is an answer with a list missing.
- **`contexts` is "not used; only for legacy compatibility", and crashes
  if given**: the service adds a string to a list.

## The claims, in the order they are judged

`verify/askcos_verify/forward.py`, run by `forward_wldn5_matches`:

| Claim | What it says | Run 136 |
|---|---|---|
| answered | every request answered or failed alike | confirmed: 646 answered by both, 26 failed by both |
| first | the same product ranked first, or the two ways round one tie | confirmed: 646 of 646; 630 the same list throughout; 1 a tie for first taken the other way round |
| distribution | under 1e-3 of the probability on other products or weighed otherwise | confirmed: 645 within it; 1 set aside, measured as a tie at a cut (below) |
| numbers | every shared product's score within 0.1 (or 1e-5 of it) and weight within 0.01 | confirmed: 31,610 compared; worst score 0.23 at -188,000; weights identical |

The list is judged as a distribution and not row by row because of what a
tie does. A tetrazole can be alkylated on either of two nitrogens that are
one nitrogen by symmetry. The two candidates score alike to the last bit
in the port (0.32792384511648365 each), and which is ranked first is the
order they were enumerated in; upstream's two differ in the last bits and
come out the other way round. Neither arm ranked anything above anything.
Row by row that is a different first product. As a distribution nothing
moved.

**The control.** The same run asks the port a second time with a removed
bond read as nothing, which is how the laptop's allocator reads it. That
arm differs from upstream in 88 requests of 646 (31 with another first
product). So the service does read the freed bond as what it was, the
setting matters, and the comparison can tell.

**The other control.** And a third time with the port's chemistry built at
RDKit 2020.09.5, the release the service pins, where the page's is
2021.03.5. Not one number changed (runs 134 and 136). The editing depends on which
of RDKit's cached valences are stale at each call, which no release
promises to keep; between these two it was kept.

## The bound, and why it is that size

- **The networks.** Against TensorFlow itself on upstream's own inputs
  (`nix/weights/convert_wldn5.py`'s probes, 64 requests, 52,704
  candidates): the classifier within 7.8e-8 of the largest score, the
  ranker within 2.0e-5. Both are float32 sums taken in another order.
- **The scores reach six figures.** An element the networks have no name
  for (the corpus has deuterium) sends the ranker past -100,000, where one
  float32 is 0.016 wide. The worst difference from upstream's service is
  0.23 at -188,000, which is 1.2e-6 of it. Hence a relative bound beside
  the absolute one.
- **Three cuts, each a decision.** The eighty best scores, the sixteen
  best changes, the hundred best candidates. A molecule with a symmetry
  has proposals that score alike but for rounding. Where a cut falls among
  them, which are kept is that rounding, upstream's as much as the port's,
  and the candidates are different from there on. The port records how
  much room each cut had (`Margins`).

**The one request.** `c1ccccc2ccccc2ccc1` under `uspto_500k`: a
bicyclic hydrocarbon from the biochemistry corpus, which the model has no
confident product for (ten products between 6% and 12%). By upstream's own
code, its proposed changes 15 to 22 score -20.76182 to within 2e-6, and
the cut is after the sixteenth: two of eight alike are kept. The eight
products the two arms share have the same scores to four decimals. The two
further down are made from different members of the eight. The comparison
sets a request aside only when its distribution moved *and* the port
measured no room at that cut, and says how many: one.

## The chemistry, held separately

At the same RDKit and the same reading of a freed bond, the C++ gives
upstream's Python's products **candidate by candidate: 6,090 of 6,090**,
and the same graph for 64 of 64 requests (`nix/chem/forward_test.mjs`, in
the build). At the page's RDKit the build counts and does not claim (58
graphs the same, since another release numbers atoms its own way); the
fermenter is what holds that.

## The gateway's wrappers

`gateway_routes_match`, run 137, against upstream's gateway: 98 steps the
same, 5 different only as documented, none otherwise. Of those, 28 are
these routes: ten answered (three reactions through the controller, by
default, with reagents and solvent as the frontend sends them, the other
model in camelCase, two requests at once, the controller's other prefix,
and the wrapper under it twice), six failures answered as a body that
says 500, seven refusals compared by status, and five of the fast filter's
route. One of the refusals is documented as different: a backend that is
not ported is a 501 here by name, and a 500 from upstream, whose stack did
not start it.

Not compared: `call-async` against upstream, which needs Celery. The
port's is its own task queue over the same function, and a real browser
asks it that way (below).

## Why the check can fail

`forward-comparison-works` runs first: an arm against itself must confirm;
another first product must refute; a tie taken the other way must not; a
product one arm lacks must refute by its probability; an arm that failed
where the other answered must refute; two arms that answered nothing must
not confirm products. And the control above is a refutation found by the
same instrument on real data.

## In a page

`hosted_site`'s claim, in a real browser with the site hosted as on Pages
(run 138 on the fermenter, all thirteen of that experiment's claims
confirmed): a bare visit asked for a product is refused, 422, naming the
module, its 20 MB and where to allow it. By a link that names the module,
with both hosts stopped, a Suzuki coupling with its conditions, asked as
the frontend's tab asks, is answered by the module's own worker; the
worker is ended and the next request starts it again from what the browser
kept, with no host asked. On the fermenter's VM: 611 ms the first time,
the worker's start and 20 MB read from the browser's store included, and
306 ms again; on a laptop (Brave), 261 ms and 154 ms.

Under node on the fermenter's VM, over all 646: 0.6 s at the median and
4.7 s at the most, where upstream's service took 0.8 s and 3.9 s. The time
is the ranker's, a candidate at a time; its inner loop is the one place in
the workspace compiled with WASM SIMD, without which it was three times
slower.

## What a worker with its own chemistry costs

PLAN.md left open what a module that is chemistry throughout would cost
under "a worker a module". Measured here: **110 MB of memory**, 42 MB the
networks' module with both models in it and 67 MB the RDKit beside it
(Emscripten's initial 64 MB, which it did not outgrow), and 1.5 MB of
code to fetch: 1.2 MB of chemistry, which is only the part of RDKit the
editing calls, and 0.3 MB of networks. For that, a request is answered in
the worker from end to end, nothing is asked of the runtime's worker, the
modules a search runs on are the bytes that were measured, and Unload
gives all of it back.

## What is not covered

- **The controller's other two backends**, `augmented_transformer` and
  `graph2smiles`: sequence models, not ported, refused by name.
- **Impurity prediction and regioselectivity**, the tab's neighbours, which
  are other modules.
- **`call-async` against upstream**, as above.
- **A tie at the eightieth score or the hundredth candidate.** Measured and
  recorded, not used to set anything aside: both are far down their lists.
  None moved a distribution here.
- **Atoms with more than ten neighbours, and no allowed candidate at
  all.** Both fail in the port. Upstream raises on the first; what its
  graph makes of the second was not found out.
- **Products are not saved in a session file.**
- **Firefox and Safari**: the worker uses WASM SIMD, which both have had
  since 2021 and 2022; not tried.

## How to re-run it

```sh
nix build .#checks.aarch64-darwin.forward-wldn5-smoke     # the whole port against upstream's recorded answers
nix run ./verify# -- experiment run askcos verify/experiments/forward_wldn5_matches.py
nix run ./verify# -- experiment run askcos verify/experiments/gateway_routes_match.py
```
