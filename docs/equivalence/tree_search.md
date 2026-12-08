# `tree_search_mcts`: the search itself

> **Times.** Any time on this page taken on the fermenter before 2026-12-08
> is slow by about seven times: its CPU was held at 500 MHz
> ([the index](README.md#times-taken-on-the-fermenter) says what was
> measured). Laptop times and every agreement result stand.

**Headline: upstream's own MCTS and the port explored the same graph, took
the same steps, asked the same questions in the same order and enumerated the
same four routes — 8 chemicals, 5 reactions, 3 iterations, 13 edges, and no
score difference at all.**

Six claims, each failing separately. The first is the one the others depend
on: two searches that explored the same graph took the same decisions,
because the graph is built by those decisions and nothing else.

| | What it says | Status |
|---|---|---|
| `explored` | every chemical and reaction reached, whether the search stopped there, and at what price | ✅ runs 59, 60 |
| `joins` | the graph's edges: which chemicals each node leads to | ✅ runs 59, 60 |
| `routes` | the enumerated routes, each as its reactions, labels resolved away | ✅ runs 59, 60 |
| `totals` | the counts upstream reports to its caller, the iteration count included | ✅ runs 59, 60 |
| `asked` | which molecules the **expander witnessed**, and how often | ✅ runs 59, 60 |
| `tree-scores` | the model score and plausibility on every reaction node | ✅ 14 compared across the two, worst **0** |

`tree-scores`' tolerance is 1e-9 and the difference is exactly zero, which is
what a replay seam buys: the scores are *inputs* on both sides, so anything
but zero would be bookkeeping rather than arithmetic.

**One of those claims was narrowed after the fact, by the other planner.**
`asked` says "the expander witnessed", not "the planner asked", because the
gateway memoises expand-one answers — so a second ask about one chemical never
reaches the expander. MCTS never asks twice (it keys a node on the SMILES), so
nothing here changed; [Retro\*](retro_star.md) does, run 57 refuted `asked` on
it, and the finding was the instrument's. What that leaves uncompared — how
often the planner asked — is now claimed by `totals`, which carries the
iteration count as of run 57. Runs 55 and 56 were re-measured as runs 59
and 60 under the stronger lens rather than left standing under the weaker
one; the numbers below are the re-measurement's, and they are the same
numbers.

**Run 59, the numbers behind the claims** (run 55's, re-measured). The deep case —
`--param buyables=leaves --param profile=bkms_unpriced` — over
`expander.TABLE`: 3 iterations, 8 chemicals, 5 reactions, 5 templates, 4
routes, 13 edges, 3 expansions asked for in the order
aspirin → salicylic acid → phenol. `bound: tree` on both arms, so the search
exhausted the table rather than being stopped by a budget. `terminated_by:
list` on both, which is the recording saying out loud that buyability came
from the named leaves and not from a catalogue. 403 seconds for the whole
run, of which the port's arm is seconds.

**Run 60, over the catalogue instead of a list** (run 56's, re-measured). The same comparison with
`--param profile=bkms` and nothing named, so buyability comes from upstream's
own seeded catalogue — the input a user actually has. All six claims confirmed
again: 1 iteration, 4 chemicals, 2 reactions, 2 routes, 1 expansion,
`terminated_by: catalogue`, and **3 chemicals priced** against the deep case's zero.
`tree-scores` 4 compared, worst 0. 966 seconds.

Both cases are worth having, and the page says which is which because the
trees differ in depth and a reader would otherwise read the difference as the
search's. The list case is deeper — it reaches benzene three reactions down —
and its prices are all zero, so it exercises route enumeration and nothing
about the pricer. The catalogue case is one expansion deep, because aspirin's
precursors are all purchasable, and it is the only one of the two that
compares a **price** on the `explored` lens. Run 35 learned the first half of
that the hard way: it named the table's leaves *and* seeded a priced
catalogue, and `buyable()` is an `or`, so the catalogue ended the search after
one expansion and the recording reported the depth as the list's doing.

**What neither run gets to show**, and it is the same limit the
upstream-against-itself runs had: a search that explores everything cannot
lose a route to reordering. The table is too small to ask the
amplification question — route discovery goes from none at two iterations to
all at three, with no budget in between. That question, and the wider one of
whether the port agrees on any tree but this one, are asked of generated
tables instead; see the next section.

The perturbed arm refuted `tree-scores` and confirmed the other five, which
is the perturbation itself and not a finding: that arm moves the table's model
scores by the ports' measured error budget on purpose.

## Over many trees: the generated tables

The two runs above are one tree each. `askcos-verify fuzz mcts` compares the
same two implementations, by the same six claims at the same 1e-9, over
tables generated to reach the branches the hand table cannot — ties, shared
precursors, loops, duplicate outcomes, dead ends, buyable intermediates,
unreadable outcomes, and `max_trees`, `max_paths`, `max_branching` and the
depth bound all biting — at every iteration budget from one to exhaustion.
Upstream's planner runs in its own process with its callees answering from
the table (`nix/golden/search_in_process.py`), so there is no gateway in this
comparison and nothing here is a claim about one. `verify/README.md`, "Many
tables, with no stack", has the method and its guards.

**2026-12-02, on the laptop: 100 tables, 6,533 searches, none differing,
worst score difference 0**; 3,240 of them enumerated routes and so compared
routes. Measured on arm64 with the substituted environment, so it is evidence
about the search and is not yet the x86_64 reference.

**It found a fault before it confirmed anything.** The port's route
enumeration built a reaction's whole cartesian product of precursor
sub-routes and then cut it to `max_trees`; upstream's is a generator and is
cut while counting. Identical answers, and on generated table 8 the port ran
out of memory on a search upstream answered in 6.5 seconds — a bare
`unreachable` trap, which is all a tab would have shown. Fixed in
`search_graph::paths::product`, with tests. It is on this page rather than
only in the commit because it is what the hand table was structurally unable
to find: four routes cannot overflow anything.

**Amplification is now measured rather than named.** Upstream against
upstream with its model scores moved, over the same tables and budgets:

| Jitter | Budgets | Partial | Order changed | Routes changed |
|---|---|---|---|---|
| 1e-4, the ports' measured error | 1,630 | 399 | 26 | **0** |
| 1e-2 | 1,630 | 399 | 320 | 41 |
| 0.2, the control | 1,630 | 399 | 796 | 126 |

All 26 order changes at 1e-4 are on tables with exactly tied scores, which
any perturbation breaks; on the 561 budgets of tables without them nothing
moved. So at the ports' measured error this search loses no route on these
tables, and the instrument demonstrably can see one move.
[Retro\*](retro_star.md) is a different story at the same error: it reorders
freely, and the routes it found changed once. What none of this shows is the
same thing under a real model's score distribution, where candidates are far
more numerous and closer together; that needs recorded real expansions and is
the remaining gap.

## What replaces what

| Upstream | In the tab |
|---|---|
| `mcts_controller.py` at pin `4cf5717`, 731 lines over six HTTP services | `modules/mcts`, a Rust crate compiled to WASM |
| `utils.py`, 779 lines, shipped in **both** search repos and byte-identical between them | `modules/search_graph`, depended on by both ports |

The second row arrived with the other planner: upstream copies `utils.py` into
each search's repo, so the port keeps one copy in a crate both depend on and
neither search depends on the other. See
[the Retro\* page](retro_star.md) for the reasoning.

**Ported**, and like `expand_one` it is a port where "ported" says almost
nothing about arithmetic. There is one multiplication and one square root in
the whole search. What this crate is, is *order*: which leaf is chosen, which
reaction is followed, what counts as finished, which routes survive pruning.
A difference does not move a number — it changes which chemistry was
explored, and every later difference is downstream of that one.

## The reference path, exactly

The caller is `askcos2_core`'s gateway, and what it sends is
`MCTSInput`. Three option objects arrive; this page is about the second and
third.

| Option | Default | On this path |
|---|---|---|
| `expansion_time` | 30 seconds | the **wall clock**, and a hard outer bound on the loop |
| `max_iterations` | `None` | set by the caller; the comparison uses 25 |
| `max_depth` | 5 | counted in **chemicals**, not reactions |
| `max_branching` | 25 | how many of a chemical's reactions must be finished for it to be |
| `termination_logic` | `{"and": ["buyable"]}` | so a chemical is terminal if and only if `bool(ppg)` or it was named |
| `max_trees` | 500 | caps the enumeration's cartesian product |
| `max_paths` | 200 | truncates the sorted routes |
| `sorting_metric` | `"plausibility"` | the product of a route's reaction plausibilities |
| `validate_paths` | `True` | a route's leaves must be terminal |
| `update` | — | **never passed**, so `full_update` never runs: no `ppg`, no `pathway_count` on any node. This is why `trees.py` reads `purchase_price` and not `ppg`, and why reading `ppg` reported every price as null in run 21 |

### The selection arithmetic, and what steers it

```text
score = rxn_score_from_model * est_value / node_visits
      + exploration_weight * sqrt(log(product_visits) / node_visits)
```

`rxn_score_from_model` is the expansion's `average_model_score`, so **the
model score is the only input from the chemistry that steers the search**.
`plausibility` is stored on the reaction node and never enters this — the
filter's influence on a tree is *membership*, since a reaction it rejects
never reaches MCTS at all. That is why `fast_filter`'s claim is `passes`
rather than its score, and why `tree_search_matches`'s perturbed arm moves
exactly `average_model_score`.

**The search is deterministic.** `import random` appears in
`mcts_controller.py` and its only use is commented out; selection does no
sampling. So the same answers give the same tree bitwise, and the comparison
is meaningful at all.

## The deliberate divergences

### 1. No wall clock, and a request without a countable bound is refused

Upstream's loop is `while elapsed_time < expansion_time and not self.done`.
A port that did the same would make its own answer a function of how fast the
browser is. So this crate bounds by `max_iterations`, `max_chemicals`,
`max_reactions` and `max_templates` — the bounds that are functions of the
input — and **refuses** a request carrying none of them rather than running
forever or inventing a clock.

The comparison side already took the same position from the other end:
`trees.py` reports a recording the clock stopped as *undecided* rather than
comparing it, because such a search explored however much that machine
managed in the time. The two halves agree, and the tab's own deterministic
budget is PLAN phase 6's.

One consequence, recorded rather than hidden: upstream reports
`first_path_time`, a duration. This crate reports `first_path_iteration`
instead — the same fact about the search with the machine left out. Nothing
claims either.

### 2. A route's labels are not UUID4s

Upstream labels every node of every enumerated route with a fresh UUID4 and
hands back `uuid2smiles` to read them, so no reader can compare labels
between two runs — `trees.py` resolves them away before claiming anything.
This crate labels the target with upstream's own NIL UUID (as upstream does)
and the rest `n1`, `n2`, … in creation order. A UUID4 would need a random
source, which in a browser means reaching outside the module for labels that
are thrown away.

The labels are **unique across the whole answer**, not per route, because
`uuid2smiles` is one map across the whole answer. Getting that wrong is the
one bug the build-time check found: four routes labelled from `n1` each
collapsed into four copies of the last one when read through the shared map.
The crate's own tests could not see it — they read a route's own nodes — and
`nix/mcts/check.mjs` reads a route the way `trees.py` does, which is why it
could.

### 3. The postfix strings are not built

Upstream enumerates routes as *strings*: a chemical's sub-route is
`"{{" + combo + "}" + rxn_uuid + "}" + chem_uuid`, and a reaction's
combination of precursor sub-routes is sorted by

```python
key=lambda x: len(x) - len(x.lstrip('{')), reverse=True
```

before being joined with commas and parsed back into a graph by
`postfix_recurse`. The strings are an encoding, not a decision — with one
exception: that sort key, which decides the order of a route's branches and
therefore which route a `max_trees` cut keeps.

This crate builds the graph directly and computes the same key, and the two
are equal provably rather than by inspection: a leaf's string has no leading
brace, and a non-leaf's is twice-nested over its own sorted combination, so

```text
braces(leaf)     = 0
braces(non-leaf) = 2 + braces(first element of its sorted combo)
                 = 2 + max over the combo's elements
```

which is twice the number of reaction steps along the route's deepest branch.

### 4. Four branches are refused rather than approximated

| Refused | Why |
|---|---|
| `score_trees`, `cluster_trees`, `sorting_metric: "score"` | the pathway ranker is a Tree-LSTM, its own component with its own page |
| `complexity_distance_guidance` | upstream's `complexity_distance_controller.py`, 431 more lines |
| the `max_elements` termination criterion | an element histogram, which the search otherwise never asks chemistry for |
| the `property_criteria` termination criterion | reads the pricer's property list, and is off on the default path |

Refused, not ignored, for the reason `expand_one`'s `Options` gives: a port
that quietly answered a different question is how a comparison confirms
nothing.

## Upstream behaviours the port encodes rather than corrects

| Behaviour | Why it is reproduced |
|---|---|
| **Neighbours are read in insertion order**, in four places | `ucb` sorts the options it built and Python's sort is stable, so two reactions with equal UCB scores are tried in the order they were added; `min(…, key=visit_count)` returns the first minimum; `_get_ancestors` and `_update_value` take `next(predecessors(…))`. A `HashMap` would reproduce the arithmetic and explore a different graph — the one difference this comparison cannot afford to introduce on its own |
| `_get_ancestors` walks **first** predecessors | So for a chemical reached by two reactions it is not necessarily the path the search just came down. The set it returns decides which precursors are rejected as loops, so a tidier version explores a different tree |
| A reaction's `est_value` **accumulates** (`+=`), the chemical above it keeps a running average | Upstream's comment attributes the average to consistency with v1. The asymmetry is load-bearing: it is what `ucb` divides by `node_visits` |
| A chemical with **no reactions at all** is finished | `min(max_branching, out_degree)` is zero and an empty sum is zero, so `0 >= 0`. This is how a dead end becomes done, and it is not written down anywhere upstream |
| A reaction with no precursors is **vacuously** done | Same shape, `all([])`. It cannot arise from a search, because a reaction is only created together with its precursors |
| The target is made non-terminal **after** being created | `_initialize` overwrites the four attributes `create_chemical_node` just set, so a search for something you can buy still searches |
| `bool(ppg)` for `buyable`, `0 < ppg <= max_ppg` for `max_ppg` | The two criteria disagree about the sign of a price. Unreachable with the data upstream ships — no row in the 739,719-row catalogue is priced at or below zero — and a port that half-mirrored it would be wrong only for somebody's own catalogue carrying a credit |
| `buyable()` is an **or** | A `custom_buyables` list is additive and cannot stop a seeded catalogue from terminating anything. Run 35 reported a one-expansion search as the list's doing for exactly this reason, which is what `trees.py`'s `terminated_by` now exists to say out loud |
| A reaction node is keyed on the **expander's own** `canonical_reaction_smiles` | Upstream does not rebuild it from the canonical precursors and the product. So an expander that spelled it differently would get a tree whose nodes never rejoin, and MCTS would not notice |
| `model_metadata` has a *list* appended into a list of dicts | When two expansions share a reaction, upstream appends `result["model_metadata"]` — itself a list — into the node's list. Nothing reads it; the shape is reproduced so the two answers match field for field |
| A fragment the expansion already priced **skips the pricer** *and* is tested against `properties=None` | So a chemical the expander priced is tested against less evidence than one the pricer priced |
| `prune` runs at most 100 passes | A bound, not a fixpoint: a graph still holding non-terminal leaves after a hundred passes keeps them |

## How the comparison works

`verify/experiments/tree_search_matches.py`, which already ran upstream
against itself and against a perturbed copy of itself. The port joins as a
fourth arm, and the claims were written before it existed.

**The expander is a table, not a model** (`askcos_verify.expander`). Upstream's
MCTS asks the gateway for one-step expansions and the gateway asks whatever
`custom_prediction_url` names, so the fake is one endpoint at the edge and the
search, its selection, its termination and its path enumeration are upstream's
own code in upstream's own environment. A difference between two searches
driven by a real model could be the model's.

**There is no recorder inside upstream's process**, and that is the one place
this component's comparison is built differently from `expand_one`'s. It does
not need one, because *everything the search's callees told it is in the
answer it gives back*:

| What the port replays | Where it comes from |
|---|---|
| every expansion | the table served it, and `expander.Call.answered` keeps each list verbatim — jitter included, which is what makes the perturbed arm's port comparable at all |
| every chemical's price | `purchase_price`, a node attribute that survives upstream's own serialisation |
| every chemical's history | likewise `as_reactant` and `as_product` |
| canonicalisation | **derived, and checked**: every chemical node in upstream's tree was made by splitting a canonical outcome, so if every fragment of every outcome appears verbatim as a chemical node then upstream's canonicalisation was the identity on those strings. A table whose strings are not canonical fails that check before anything is compared, rather than producing a tree that differs for a reason nobody wrote down |

So every number the port is handed is upstream's own, and there is one fewer
conda environment, one fewer stack stage, and one fewer place where two
implementations could be given different inputs.

`scscore` is absent from the recording because nothing asks for it: its only
reader is the `max_scscore` criterion, off on the default path. A request that
switched it on comes back `incomplete`, naming the molecule — which is the
right answer to a recording that does not cover the question.

### Three places a difference is caught before a fermenter is involved

1. **The crate's own tests.** The first of them replays the table and asserts
   the tree *upstream itself produced* from it (run 36,
   `verify/golden/tree_fixed_expander.json`): eight chemicals, five reactions,
   three iterations, four routes, thirteen edges, and the three molecules the
   expander was asked about in that order.
2. **`nix build .#checks.<system>.mcts-smoke`**, which writes the fixture
   recording, runs the real runner over it and checks the answers — the wasm
   bridge, the runner's line handling, and the recording format that two
   languages have to agree on by hand. Seconds.
3. **A stage of the flow itself**, `port_replays_the_golden_tree`, which
   replays that same recorded upstream tree through the port and *refuses*
   rather than reporting if the verdict is anything but confirmed. It needs no
   stack, so it runs before one is built.

The third is not a substitute for the run: it replays one recorded search,
while the flow records a fresh one and compares that. Without the fresh one,
the golden file would quietly become the definition of correct.

## What is not covered

- **the value network**: `retro_star`'s guidance, its own component. [The
  Retro\* planner](retro_star.md) has its own page and its own measurement.
- **The pathway ranker, clustering, and `sorting_metric: "score"`** — refused
  above, and the ranker is its own component.
- **The real one-step model.** Both arms are driven by a table, deliberately.
  What a search driven by the real expander does is the end-to-end question
  PLAN phase 5 ends on, and the amplification arm already measures the part of
  it that does not need the port.
- **A clock-bounded search.** Not comparable, by construction, from either
  side.
- **`return_first`**, which stops the search at the first route found and
  turns off scoring and clustering. Implemented, never exercised.
- **Route-level amplification under a real model's scores.** Measured over
  generated tables (above): no route moves at the ports' error. Not measured
  where scores are as dense as a real expansion's.
- **The generated-table comparison on x86_64**, at upstream's own pins. It has
  only been run on the laptop.
- **The gateway, over anything but the hand table.** The generated tables are
  searched with no gateway in the loop.
- **The `KeyError` upstream raises** when path enumeration meets a reaction
  with no precursors. The port refuses instead, naming it. It cannot arise
  from a search either implementation ran.
