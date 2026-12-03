# `tree_search_retro_star`: the other planner

**Headline: upstream's own Retro\* planner and the port explored the same
graph over five iterations, took the same steps, asked the expander the same
questions and enumerated the same four routes — with no score difference at
all.**

The same six claims as [the MCTS page](tree_search.md)'s, because the two
planners answer in the same shape and one reader serves both arms.

| | What it says | Status |
|---|---|---|
| `explored` | every chemical and reaction reached, whether the search stopped there, and at what price | ✅ run 58 |
| `joins` | the graph's edges: which chemicals each node leads to | ✅ run 58, 13 edges |
| `routes` | the enumerated routes, each as its reactions, labels resolved away | ✅ run 58, 4 routes |
| `totals` | the counts upstream reports, the iteration count included | ✅ run 58, 5 iterations |
| `asked` | which molecules the **expander witnessed**, and how often | ✅ run 58 |
| `tree-scores` | the model score and plausibility on every reaction node | ✅ run 58, 10 compared, worst **0** |

**Run 58, the numbers.** The deep case over `expander.TABLE` —
`--param buyables=leaves --param profile=bkms_unpriced` — with 11 molecules'
ring counts and canonical forms recorded from the planner's own module, none
of them unreadable: 5 iterations, 8 chemicals, 5 reactions, 5 templates, 13
edges, 4 routes, and 3 expansions reaching the expander. `bound: tree` and
`terminated_by: list` on both arms. 156 seconds.

**Over many trees, 2026-12-02, on the laptop: 33 generated tables, 8,279
searches, none differing, worst score difference 0**; 4,572 of them
enumerated routes. `askcos-verify fuzz retro_star` runs upstream's own
`RetroStar` class in its own process with its callees answering from a
generated table, at every iteration budget up to exhaustion, and replays each
search through the port — the same six claims at the same 1e-9.
`verify/README.md`, "Many tables, with no stack", has the method. Two things
are particular to this planner:

- **`asked` is the planner's own list there, repeats included.** With no
  gateway cache between the planner and the table, the "how often" half of
  the lens that run 57 had to give up is compared directly, and agrees.
- **The planner is sensitive to its scores at the ports' measured error.**
  Upstream against upstream with model scores moved by 1e-4: the order of
  expansion changed at 883 of 2,139 budgets, and the routes found changed at
  one — on a table with no exact ties, at a budget where the search was
  partial. MCTS over the same kind of table changed order at 26 of 1,630 and
  no route. So once the port's own scores drive a budget-bounded Retro\*
  search, identical routes are likely and not guaranteed, and the claim will
  have to be a set comparison with a stated allowance rather than an
  identity. Nothing about the port: this is upstream's own behaviour.

The tables carry rings on a quarter of their molecules, so `number_of_rings`
is not zero everywhere; the seven of forty seeds whose tables hold an
unreadable outcome are left out, since this planner raises on one. Measured
on arm64 with the substituted environment — not yet the x86_64 reference.

Five iterations for three expansions is not an error in either arm, and it is
the clearest number on this page: the planner asked five times and the
gateway's cache answered two of them, so the expander witnessed three. That
is also how the first run of this comparison refuted — see below.

## What the first run found, and what it was

**Run 57 refuted `asked`, and the refutation was the instrument's.** Five of
six claims confirmed; `asked` reported the port asking about salicylic acid
and phenol twice each where upstream asked once. Three facts settled it:

- both arms reported **5 iterations**, and every iteration of either planner's
  loop is exactly one `expand_one` call, so upstream's planner also asked five
  times;
- the trees agreed on every other lens, which requires the planner to have
  received five answers;
- deduplicating the port's five asks gives upstream's three, exactly.

The gateway memoises expand-one answers (`askcos2_core/utils/cache.py`, keyed
on the request and dropped only when the gateway restarts), so upstream's
repeat requests never reached the table. The port has no gateway in front of
it. MCTS never noticed because it keys a node on the SMILES and asks about
each chemical once; this planner makes a node per occurrence and asks again.

Two changes followed, neither of them to the port. The gateway's own rule is
applied on the comparison's side, where the gateway is
(`searches.through_the_gateway_cache`), so both arms record what the expander
witnessed — the identity for MCTS. And because that leaves "how often the
planner asked" uncompared, `trees.Counts` now carries the **iteration count**
and `totals` claims it: without that, a port that ran a different number of
expansions and reached the same molecules would pass. The MCTS runs were
re-measured under the stronger lens rather than left standing under the
weaker one.

Giving the port a cache would have made the lens agree and was the wrong
answer: the cache is the gateway's, not the planner's, and fitting a port to
an instrument is how a comparison stops measuring anything.

## What replaces what

| Upstream | In the tab |
|---|---|
| `retro_star_controller.py` at pin `7a35905`, 676 lines | `modules/retro_star`, a Rust crate compiled to WASM |
| `utils.py`, shipped in **both** search repos and byte-identical between them | `modules/search_graph`, depended on by both ports |

That second row is the structural decision on this page. Upstream copies
`utils.py` into each planner's repo — at the pins this repository tracks the
two files differ by a trailing space in a comment — and everything in it is
shared, because enumerating routes from an explored graph does not depend on
how the graph was explored. Two copies in Python can drift; one crate here
cannot, and **neither planner depends on the other**, which is the
relationship that actually exists upstream.

## How this differs from MCTS, which is why both are worth comparing

MCTS walks down from the target by upper confidence bound and pushes values
back up the path it came down. Retro\* keeps a **cost** per node and always
expands the cheapest unexpanded chemical anywhere in the tree.

| | MCTS | Retro\* |
|---|---|---|
| Selection | walk from the root, UCB at each level | read the frontier, take the smallest `Vt` |
| What steers it | `average_model_score`, through `q_sa` | `rn`, built from `1 - average_model_score` and the value function |
| A chemical reached twice | one node; the graph is a DAG | **one node per occurrence**, `_1`, `_2` …; the graph is a tree, collapsed only when routes are read off |
| Value function | none | `number_of_rings` by default, the value network if asked |
| Depth bound | checked during selection | enforced at creation: a chemical at `max_depth` is `done` the moment it exists |
| `exploration_weight` | read | **present in the options and never read** |

The per-occurrence nodes are the difference that shows up first in a
recording: this planner asks the expander about the same molecule more than
once, so `trees.py`'s `asked` lens sees five expansions over the table where
MCTS's sees three. It is also why the pricer, the historian and the value
function are asked once per occurrence rather than once per chemical.

### The cost arithmetic, exactly

- `Vm` is the value function's guess for a chemical, and `0.0` once it is
  terminal. On the reference path the function is `number_of_rings`, because
  `use_value_network` is `False` in `BuildTreeOptions`.
- a chemical's `rn` starts at its `Vm`;
- a reaction's `rn` is `(1 - average_model_score)` plus its precursors' `rn`.
  Not upstream's commented-out `-log(clip(score, 1e-3, 1))` — the live line is
  the subtraction;
- `Vt(R|T)` is `Vt(parent) - rn(expanded chemical) + rn(R)`, or just `rn(R)`
  for a reaction directly under the target;
- and when a chemical's `rn` improves, the change propagates to its parent
  reaction, to that reaction's *other* children and down through their whole
  subtrees (upstream's Algorithm 3), and then on up.

So a ring count is enough to reorder the search: it enters a chemical's cost,
which enters its parent reaction's, which decides what gets expanded next.
`modules/retro_star`'s tests pin exactly that — the same two-branch table with
and without an extra ring, choosing differently.

## The deliberate divergences

### 1. The value network is refused, not stood in for

`use_value_network: true` asks for a 2048→128→1 MLP over Morgan fingerprints
with a softplus head, trained weights and all. It is its own component — its
own row in the README, its own conversion — and it is **off on upstream's
default path**. Standing `number_of_rings` in for it would compare a different
search while reporting agreement about this one, so the port refuses the
option.

### 2. An unreadable SMILES is refused, where MCTS skips it

The one place the two planners handle the same input differently, and it is
upstream's difference rather than the port's. MCTS's `canonicalize_smiles`
returns `""` and its caller skips the precursor; this planner's is

```python
def canonicalize_smiles(smiles: str) -> str:
    return Chem.MolToSmiles(Chem.MolFromSmiles(smiles), isomericSmiles=True)
```

with no guard, so an unreadable outcome is an exception out of RDKit. The port
reports it rather than crashing — and rather than skipping, which would make
it explore a tree upstream never reaches.

### 3. No wall clock, deterministic route labels, an iteration in place of a time

All three exactly as on [the MCTS page](tree_search.md), for the same reasons
and with the same consequences. The loop is
`while elapsed < expansion_time and not done`; this crate bounds by
iterations, chemicals, reactions and templates, and refuses a request carrying
none of them.

### 4. `exploration_weight` is not accepted

It is in upstream's `BuildTreeOptions` for this planner and its controller
never reads it — MCTS's knob, left in a shared options model. Accepting an
input that decides nothing is how a comparison comes to look better posed
than it is.

## Upstream behaviours the port encodes rather than corrects

| Behaviour | Why it is reproduced |
|---|---|
| `_expand` returns **without setting `expanded`** when the expander answers nothing | What takes the node off the frontier is `_update`, whose `min()` over an empty sequence raises and is caught by setting `done`. A port that set `expanded` in `_expand` would agree on this table and diverge wherever the order matters |
| `total_templates` counts reactions under the **first occurrence** of each chemical only | `self.chemicals` holds bare SMILES and the sum indexes the tree with them, so it reads the unsuffixed node and ignores every repeat. It works at all only because the first occurrence is the one keyed without a suffix |
| The sibling update shifts a **terminal** leaf's `rn` | Algorithm 3 walks every sibling subtree without asking whether a node is finished, so a purchasable leaf's cost moves. Nothing reads it afterwards; the arithmetic is reproduced rather than tidied |
| `max_branching` is compared **without** `min(…, out_degree)` | Where MCTS takes the smaller of the two, this planner does not — so a chemical with no reactions is *not* finished by that test here. It is finished by the empty-`min()` path instead |
| The depth test `min_depth >= max_depth` is **live** | It is commented out in MCTS. With the target at depth 1 rather than 0, a chemical at `max_depth` is done when it is created |
| The target is made non-terminal **after** being created | As in MCTS: `_initialize` overwrites the four attributes `create_chemical_node` just set, so a search for something purchasable still searches |
| `bool(ppg)` for `buyable`, `0 < ppg <= max_ppg` for `max_ppg` | The shared `is_terminal`, so the same sign asymmetry, and the same `or` that means a buyables list cannot stop a catalogue |
| A reaction node is keyed on the **expander's own** `canonical_reaction_smiles` | Upstream does not rebuild it. Two occurrences of one reaction are still two nodes here, and collapse back to one |

## How the comparison works

`verify/experiments/retro_star_matches.py`, with upstream's planner against
the port over the same fixed expander table the MCTS flow uses — so the
chemistry is identical between the two flows and the difference between them
is the planner.

Everything about the seam is as the MCTS flow has it, with **one addition**:

| What the port replays | Where it comes from |
|---|---|
| every expansion | the table served it, and `expander.Call.answered` keeps each list verbatim |
| every chemical's price | `purchase_price`, a node attribute that survives upstream's serialisation |
| every chemical's history | likewise `as_reactant` and `as_product` |
| **every ring count** | `nix/golden/record_rings.py`, asked of the planner's own module in upstream's own environment |
| **every canonical form** | the same recorder, and recorded rather than derived |

The ring counts are the addition and the reason this flow has a recording
stage the MCTS flow does not need: `Vm` is **not** in upstream's
`PATH_KEY_DICT`, so it is stripped before the answer leaves the module. It is
the one input to this planner that cannot be read back out of what it
answered, and computing it with *our* RDKit would turn a chemistry difference
into a planner difference and report it as the port's fault.

Canonicalisation is recorded here rather than derived-and-checked as it is for
MCTS, for the reason in divergence 2: a `null` is a real answer that the port
must refuse on, and a derived identity cannot express one.

### Where a difference is caught before a fermenter is involved

1. **The crate's own tests**: 20 of them, including the reaction-number
   arithmetic (two branches, chosen differently when a ring count changes),
   the per-occurrence nodes, the dead end that is finished by `_update` rather
   than by `_expand`, and the holes — a missing ring count for a *terminal*
   chemical is named, because upstream asks before it looks at `terminal`.
2. **`nix build .#checks.<system>.retro-star-smoke`**, which runs the real
   runner over a fixture recording: the wasm bridge, the runner's line
   handling, and the five-expansion answer this planner owes where MCTS owes
   three.

## What is not covered

- **The value network**, refused above. It is still ☐ in the README, and this
  page does not make it any less so.
- **A recorded upstream tree to replay before the stack comes up.** The MCTS
  flow has one (`verify/golden/tree_fixed_expander.json`, run 36) and a stage
  that refuses if the port cannot reproduce it. This planner has no golden
  yet; the first run is what produces one, and the stage is worth adding once
  it exists.
- **The real one-step model.** Both arms are driven by the table,
  deliberately, exactly as in the MCTS flow.
- **Route-level amplification under a real model's scores.** Measured over
  generated tables (above), where one route in 2,139 budgets moved at the
  ports' error; not measured where scores are as dense as a real expansion's.
- **The generated-table comparison on x86_64**, and **an unreadable outcome**,
  which the generated tables leave out for this planner.
- **A clock-bounded search**, not comparable from either side.
- **`return_first`**, implemented and never exercised.
