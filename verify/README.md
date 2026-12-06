# verify: the verification flow

This directory answers one question: **does the port still agree with upstream?**
It stands upstream's own stack and this repo's port up on a Linux machine, walks
both through the same trial, and compares what they produce.

**You do not need any of this to build or run askcos in a browser tab.** It has
a flake of its own so that the repo's top-level flake — and `nix flake check` —
never evaluate it. Reach for it when an upstream version moves, or when you want
the reference that a laptop cannot produce: upstream's own `rdchiral_cpp` pin, on
x86_64.

How to get a fermenter and use one is in
[../docs/fermenter.md](../docs/fermenter.md). The framework underneath is
[ferment](https://github.com/MatrixManAtYrService/ferment), pinned in
`flake.lock`.

## What it does today

The first three increments: setup and teardown, the
candidate's page driven with nobody attached, and the comparison as an
experiment the fermenter runs by itself. A *fermenter* is a VM that holds
ferment's server, a btrfs volume that checkpoints are snapshots of, and
upstream's stack as process-compose processes.

```
nix run ./verify# -- fermenter create askcos --host my-host
nix run ./verify# -- attach askcos            # hold this open in a terminal
nix run ./verify# -- stack up askcos          # build upstream's launchers, run them
nix run ./verify# -- board askcos             # what's ready, what's still starting
nix run ./verify# -- gateway askcos /api/...  # one request, through the server
nix run ./verify# -- checkpoint askcos "seeded"
nix run ./verify# -- stack down askcos        # stop it; the volume stays
nix run ./verify# -- fermenter rm askcos      # the VM and its disk, gone
```

The VM has no egress of its own, so anything that fetches has to run while
`attach` is holding the proxy: the first `fermenter create`, and the first
`stack up`, which resolves upstream's six conda environments (minutes,
gigabytes). After that the VM works detached.

Teardown has three grains, coarsest last: restore a checkpoint, `stack down`,
`fermenter rm`. The second keeps the volume, so the next `stack up` starts warm.

## The experiment

One command runs both arms over the same corpus and judges the result:

```
nix run ./verify# -- experiment run askcos verify/experiments/templ_rel_matches.py
nix run ./verify# -- experiment ls askcos          # the runs, newest first
nix run ./verify# -- experiment log askcos 3 --follow
nix run ./verify# -- experiment show askcos 3      # its claims, then its report
```

The run belongs to the fermenter, not to the terminal that started it: the
script is posted to the server, which runs it in a systemd unit of its own, so
Ctrl-C stops watching and nothing else. That matters because the expensive half
is a WASM compile and six conda environments.

The script's stages are ordered by cost, cheapest first, and the cheapest one
is a check that the comparison can still *refute*: it compares the recording in
`golden/` with itself (which must be confirmed) and then with a copy whose
precursors have moved (which must be refuted). A flow whose checks cannot fail
would report every run as agreement. Each stage is checkpointed, so a second
run restores what the first made instead of making it again, and a stage is
keyed on the pushed commit — new code re-runs it, unchanged code does not.

Before any of that, the server lints and type-checks the script with ruff and
`ty` and refuses to start a run that fails either. It is the same idea one
level up: a misspelt field should cost two seconds, not twenty-five minutes of
recording followed by a `NameError`.

What the run claims is in `askcos_verify/compare.py`, in the order that makes a
refutation informative: that both arms asked the model the same question
(canonical SMILES and Morgan bits), then that they gave the same answer
(applied templates in rank order, with their precursor sets), then — only
between two recordings that both carry scores — that no score moved by more
than 1e-6. Rank *numbers* are reported and never claimed: a template's rank
counts the unapplied templates above it, so a rank can move while every answer
stays put. `askcos_verify/lenses.py` holds those decisions, with the measured
evidence for each.

Before the answers are compared, each arm is narrowed to the answers the
cumulative-probability cut cannot have removed (`askcos_verify/cut.py`). The
service keeps templates until their probabilities sum to 0.999, so two arms
whose probabilities differ in the seventh decimal keep a different number of
them, and the difference is always the last one. That is float arithmetic
deciding a boundary, not the port disagreeing, and `nix/checks/compare_templ_rel.mjs`
has set those aside and counted them since phase 2. Deciding it needs the whole
distribution — the cut counts templates that produced nothing — so the run
recomputes the logits (`nix run .#logits-templ-rel`) over the fingerprints
upstream recorded. Measured on the two committed recordings: **1** answer set
aside, after which all 76 molecules agree exactly.

## Tree search, with the model replaced by a table

```
nix run ./verify# -- experiment run askcos verify/experiments/tree_search_matches.py
```

Upstream's MCTS asks the gateway for one-step expansions, and the gateway asks
whatever `tree_search_expand_one`'s `custom_prediction_url` names. So
`askcos_verify/expander.py` serves a five-molecule table on `127.0.0.1:9399`,
`EXPAND_ONE_URL` points the gateway at it, and the search runs on
`mongo, gateway, mcts` — no weights, no TorchServe, no `expand_one`. The
search itself, its selection, its termination and its path enumeration are
upstream's own code; the fake is one endpoint at the edge, and no upstream
file is patched to install it. `python -m askcos_verify.expander` serves the
same table for poking at a standing stack by hand.

What that buys is a comparison about the *search*: a difference between two
searches driven by a neural model could be the model's.

`askcos_verify/trees.py` says what "the same search" means — the graph is the
answer, each node with whether the search stopped there and at what price;
route node ids are UUID4s per run and so are resolved to SMILES; times are
recorded and never claimed; scores are compared by delta. Only fields the
answer really carries: upstream deletes every node attribute outside its
`PATH_KEY_DICT` before replying, so the search's own `expanded` and `done`
bookkeeping is not available, and recording it anyway gave two fields that
were `False` everywhere and agreed for free.

The guard template relevance has no counterpart for is the bound: MCTS runs
`while elapsed < expansion_time and not done`, so each recording says which
bound stopped it, measured from the build time upstream reports, and a run the
clock ended is reported undecided rather than compared.

The run records twice, with a stack restart between, because the gateway
memoizes expand-one answers until it restarts: without that the second
recording would be a replay of the first. Since the seed landed the searches
end on upstream's own catalogues rather than on a list in the file, which ends
them sooner — aspirin's precursors are all purchasable — so a deeper tree now
needs a table whose intermediates are not.

**The port's arm is the fourth.** `modules/mcts` replays the first arm's
recording and is judged against it — against the *first* arm specifically,
because that is the one whose answers it was handed; judging it against the
second would compare two recordings as well as two implementations.

Where its recording comes from is the one place this flow is built
differently from the expansion flow below it. There is **no recorder inside
upstream's process**, because there is nothing to record that upstream does
not already report: the table served every expansion and keeps each list
verbatim (`expander.Call.answered`, jitter included), and `purchase_price`,
`as_reactant` and `as_product` are node attributes that survive upstream's own
serialisation. Canonicalisation is the one answer that is not in the response,
and it is **derived and then checked** — every chemical node was made by
splitting a canonical outcome, so if every fragment of every outcome appears
verbatim as a chemical node then canonicalisation was the identity on those
strings, and a table whose strings are not canonical is refused before
anything is compared.

So every number the port is handed is upstream's own, and the port answers in
upstream's own payload shape — `{"uds": …, "stats": …}` — so
`askcos_verify.trees` reads both arms. One reader over two arms means a
difference cannot be the reader's.

Three places a difference is caught before the fermenter is involved, cheapest
first: the crate's own tests, whose first case asserts the tree upstream
itself produced from this table (run 36, `verify/golden/tree_fixed_expander.json`);
`nix build .#checks.<system>.mcts-smoke`, which runs the real runner over a
fixture recording and checks the answers, covering the wasm bridge and the
format two languages agree on by hand; and `port_replays_the_golden_tree`, a
stage of this flow that replays that same recorded tree through the port and
**refuses** if the verdict is anything but confirmed — no stack, so it runs
before one is built. None of the three replaces the run: they replay a
recorded search, while the run records a fresh one, and without the fresh one
the golden file would quietly become the definition of correct.

### The third arm: how much a search amplifies a rounding error

A tree search feeds each expansion's scores back into what it explores next,
so a difference far below any tolerance can reorder two expansions and send
two trees structurally apart. Whether that happens at *our* error budget is
the open risk in PLAN's phase 5, and answering it does not need the port:
upstream can be run again with the table's scores moved by exactly the
difference the ports have been measured to have.

`expander.Jitter` does that, defaulting to the measured worst differences —
1e-4 for a model score (`retro_template_relevance` against the service) and
3.9e-6 for a plausibility (`fast_filter`, run 33). The offsets are blake2b of
the molecule and rank rather than `random` or `hash`: a perturbed arm that
answered differently each time it was asked would be indistinguishable from a
search that is sensitive to perturbation, and Python's built-in `hash` is
salted per process for `str`, so the same molecule would move differently in
two runs of one experiment. Being a pure function of the question also makes
the gateway's memoization harmless.

The reproducibility claim must confirm. The amplification claim is allowed to
refute and still be the run's result, because there a difference is the
measurement rather than a fault.

**What the arm measures, and what it does not.** MCTS's selection is

```
score = rxn_score_from_model * est_value / node_visits
      + exploration_weight * sqrt(log(product_visits) / node_visits)
```

and `rxn_score_from_model` is `average_model_score`, so the model score is the
one number that steers the search. `plausibility` is stored on the node and
never enters that arithmetic — the filter's influence on a tree is
*membership*, since a reaction it rejects never reaches MCTS at all. So this
arm measures the retro model's budget faithfully and says nothing about the
filter's, which is after the fact why `fast_filter`'s claim is `passes` rather
than its score.

It is meaningful at all because **MCTS is deterministic**: `import random`
appears in `mcts_controller.py` and its only use is commented out, selection
does no sampling, and this experiment bounds by `max_iterations` rather than
the 30-second wall clock upstream defaults to. Same answers, same tree,
bitwise. A wall-clock bound would make the whole comparison nondeterministic
for a trivial reason, which is also why the tab will need a deterministic
budget of its own — see PLAN's phase 6.

**What the port's arm measured.** All six claims confirmed, twice, against
freshly recorded upstream searches. (Runs 55 and 56 measured the same two
cases before `asked` was narrowed and `totals` strengthened — see the other
planner's section below — and were re-run as 59 and 60 rather than left
standing under the weaker lens. The numbers did not move.)

- **run 59**, the deep case (`--param buyables=leaves --param profile=bkms_unpriced`):
  3 iterations, 8 chemicals, 5 reactions, 13 edges, 4 routes, the three
  expansions asked for in the same order, `tree-scores` 10 compared with a
  worst difference of exactly 0. `terminated_by: list`, every price zero.
- **run 60**, over the catalogue (`--param profile=bkms`, nothing named): 1
  iteration, 4 chemicals, 2 reactions, 2 routes, 1 expansion,
  `terminated_by: catalogue` and 3 chemicals priced — the only one of the two
  that compares a **price** on the `explored` lens, since the deep case's are
  all zero.

Both arms `bound: tree` in both runs, so each search exhausted the table
rather than being cut off. And in both runs the
`port_replays_the_golden_tree` stage confirmed the port against a recorded
upstream tree before the stack was built.

**What it has measured so far.** Run 36, over the table at depth three with
`--param buyables=leaves --param profile=bkms_unpriced`: three iterations,
eight chemicals, five reactions, four routes. Upstream against itself
confirmed on every lens with a worst score difference of exactly 0. Upstream
against upstream-perturbed confirmed `routes`, `explored`, `joins`, `asked`
and `totals`; only `tree-scores` refuted, which is the perturbation itself
and not a finding.

**And the limit that reading still has.** Run 36's `bound` is `tree` — the
search exhausted the table — and a search that explores everything cannot
lose a route to reordering, whatever the scores do. So the result says
"nothing observable moved", not yet "the search is insensitive at this
budget"; the instrument has no room to be sensitive. Distinguishing the two
needs a search the *iteration bound* stops, where the order decides which
part of the tree was reached before the budget ran out.

Run 37 tried exactly that, `--param max_iterations=2`, and found **the table
is too small to ask the question**. At two iterations the search is
`bound: iterations` as intended, and `explored` and `asked` become real
order-sensitive claims — six chemicals, three reactions, two expansions in a
particular order — but `paths` is 0, because no complete route to a leaf
exists yet. At three it is exhaustive. Route discovery goes straight from
none to all, with no budget in between where some routes are found and
others are missed, which is the only regime in which route-level
amplification can show up at all.

So over this table it is a **named gap, not a result**: measuring route-level
amplification needs a wider and deeper table, one whose routes appear
progressively across a range of iteration budgets. Growing `expander.TABLE`
would cost a new recording for every fixture keyed to it, so it was not
grown. The question is asked of *generated* tables instead, which are a
second table rather than a larger first one and cost no fixture anything:
see "Many tables, with no stack" below. The `routes: confirmed` above is
still never to be read as more than it is.

Three parameter choices have now each produced a confirmation that measured
less than it appeared to, each in a different way: run 35's search was one
expansion deep (see PLAN phase 5), run 36's was exhaustive, run 37's had no
routes to compare. All three confirm as loudly as a real result. Run 37's
version is now impossible — `compare._same` refuses to decide a lens that
saw nothing on either side — and the general defence is to state the bound a
claim was computed under, which is why `bound` and `terminated_by` are in
every recording.

## The other planner, over the same table

```
nix run ./verify# -- experiment run askcos verify/experiments/retro_star_matches.py
```

`tree_search_retro_star` against `modules/retro_star`, with the same table,
the same lenses and the same refusals as the MCTS flow above — because the two
planners answer in the same shape and `askcos_verify.trees` reads both. What
differs is everything about how they get there: MCTS walks down from the
target by upper confidence bound, while Retro* keeps a cost per node and
always expands the cheapest unexpanded chemical anywhere in the tree.

Two differences change what the flow has to do:

- **the value function is an input to every cost.** `use_value_network` is
  false by default, so the function is `number_of_rings`, and a ring count
  initialises a chemical's reaction number — which is part of its parent
  reaction's, which decides what gets expanded next. `Vm` is *not* in
  upstream's `PATH_KEY_DICT`, so it is the one input to this planner that
  cannot be read back out of what it answered: `nix/golden/record_rings.py`
  asks the planner's own module, in upstream's own environment, and the port
  replays the answer. That is the only recorder in either search flow.
- **every occurrence of a chemical is its own node.** MCTS keys a node on the
  SMILES, so a chemical reached twice is one node; this planner suffixes
  repeats `_1`, `_2` … and collapses them back only when the routes are read
  off. So it asks the expander about the same molecule more than once.

That second one is what found the bug in this harness, and it is worth
reading in full because the finding was the instrument's rather than the
port's.

### What the gateway's cache hides, found by run 57

Run 57 confirmed five claims and refuted `asked`: the port asked about
salicylic acid and phenol twice each, upstream once. Three facts settled what
that was.

- Both arms reported **5 iterations**, and every iteration of either planner's
  loop is exactly one `expand_one` call — so upstream's planner asked five
  times too.
- The trees agreed on every other lens, which requires the planner to have
  received five answers.
- Deduplicating the port's five asks gives upstream's three, exactly.

The gateway memoises expand-one answers (`utils/cache.py`, keyed on the
request, dropped only when the gateway restarts), so upstream's repeat
requests never reached the table. The port has no gateway in front of it, so
`asked` was comparing the planner's asks against what survived a cache. MCTS
never noticed: it asks about each chemical once, so for it the two are the
same list.

Two changes followed, **neither of them to the port**:

- `searches.through_the_gateway_cache` applies the gateway's own rule on this
  side, where the gateway is, so both arms record what the *expander
  witnessed*. For MCTS it is the identity.
- that leaves "how often the planner asked" uncompared, so `trees.Counts`
  carries the iteration count and `totals` claims it. Without that, a port
  that ran a different number of expansions and reached the same molecules
  would pass.

Giving the port a cache would have made the lens agree and was the wrong
answer: the cache is the gateway's, not the planner's, and fitting a port to
an instrument is how a comparison stops measuring anything. The MCTS runs were
re-measured under the stronger lens rather than left standing under the
weaker one.

**What it has measured.** Run 58, the deep case: all six claims confirmed —
5 iterations, 8 chemicals, 5 reactions, 13 edges, 4 routes, 3 expansions
witnessed, and `tree-scores` 10 compared with a worst difference of exactly 0.
Eleven molecules' ring counts and canonical forms recorded from the planner's
own module, none unreadable. `docs/equivalence/retro_star.md` carries the
divergences and the gaps.

## Many tables, with no stack

```
cd verify
nix develop . -c python -m askcos_verify.cli fuzz mcts --seeds 0:100 --sweep-to 150
nix develop . -c python -m askcos_verify.cli fuzz retro_star --seeds 0:40 --sweep-to 150
```

Through the dev shell rather than `nix run ./verify#` until the new files are
committed: a flake only sees what git tracks. A run keeps little — one
table's requests at a time, deleted once judged — because a sweep's requests
each carry the whole table, and the first long run of this filled a disk.

Add `--work /Volumes/somewhere` (or set `ASKCOS_VERIFY_WORK`) to put the
requests and answers on another disk; they are the bulk of a run, and the
report itself is small.

Everything above compares the two planners over `expander.TABLE`: four
molecules, one tree. This compares them over **generated** tables
(`askcos_verify.tables`), a hundred at a time, at every iteration budget from
one up to the budget that exhausts each table — and it runs on a laptop in
minutes, because upstream's planner is run in its own process rather than
behind a gateway.

**How upstream runs without a stack.** Both planners copy six module-level
HTTP clients onto `self` in their constructor. `nix/golden/search_in_process.py`
runs inside the planner's own conda environment
(`nix run .#upstream-python-mcts`), imports the planner's own class, and
assigns over three of those attributes — the expander, the pricer, the
historian — with lookups into a table. Not a line of upstream is patched;
selection, the tree, termination and path enumeration run as shipped. It is
the fixed expander's seam moved from a socket at the gateway's edge to an
attribute on the object, and it takes a search from several minutes to a
fraction of a second.

What that gives up: the gateway is not in the loop, so this says nothing
about its validation, its model-name check or its expand-one cache. The
fermenter flows above still cover those, over the hand table. And a run on
anything but x86_64-linux uses the substituted environment
`nix/upstream/modules.nix` records, so it is evidence about the search and
not the reference.

**The tables aim at upstream's branches**, not at chemistry: exact score
ties, near ties, a precursor shared by two reactions, a precursor that is its
own ancestor, the same outcome twice in one expansion, dead ends, buyable
intermediates, buyability by price and by list and by both, a price carried
on the expansion, an outcome RDKit cannot read, and options that make
`max_trees`, `max_paths`, `max_branching` and the depth bound bite.
`verify/tests/test_tables.py` fails if the generator stops producing any of
them. Every draw is a hash of the seed, so table 8 is table 8 everywhere.

**Two verdicts, and each says `undecided` when the run could not have shown
otherwise** — the saturated probes of runs 26, 35, 36 and 37, guarded against
by name (`askcos_verify.fuzz`'s docstring lists the four, and
`verify/tests/test_fuzz.py` makes each one fire):

- `agreement`: the port against upstream, search by search, by
  `compare.judge_trees` at the same 1e-9. Undecided unless every lens
  confirmed on some search and upstream's *perturbed* search refuted against
  the port's unperturbed one.
- `amplification`: upstream against upstream with its model scores moved.
  Undecided unless some budget was partial — some routes found, not yet the
  final ones — and unless the largest jitter, a control, moved a route.

### What it found, 2026-12-02, on the laptop

**A fault in the port, on the first run that reached it.** Generated table 8
at a jitter of 0.01: upstream answered in 6.5 seconds and the port's module
trapped with a bare `unreachable`. Replayed natively it was killed for
memory. `search_graph::paths::product` built the whole cartesian product of
a reaction's precursor sub-routes and truncated it to `max_trees` afterwards;
upstream's is a generator that `get_rxn_paths` breaks out of. Same answer,
and 500³ cloned sub-routes for a reaction with three precursors holding 500
each. Fixed by cutting while counting, with four tests beside it. The hand
table has four routes and could never have reached this; a real search over
a real model would have, in a tab, with no message.

One thing the fault taught the harness: a trap leaves the WASM module
unusable, so every request after it failed the same way and one fault first
read as 3,593. The first is now counted as the disagreement and the rest
apart from it.

**Agreement, with the fix in:**

| | Tables | Searches compared | Differing | Worst score difference | Searches whose routes were compared |
|---|---|---|---|---|---|
| `tree_search_mcts` | 100 | 6,533 | 0 | 0 | 3,240 |
| `tree_search_retro_star` | 33 | 8,279 | 0 | 0 | 4,572 |

For Retro* this is also the first comparison of how *often* the planner asks:
with no gateway cache between the planner and the table, `asked` is the
planner's own list on both sides, repeats included, which is the half of that
lens run 57 had to give up.

**Amplification** — budgets at which upstream's own search changed when its
model scores were moved, out of every budget run:

| Planner | Jitter | Budgets | Partial | Order changed | Routes changed | …of which on tables with no exact ties |
|---|---|---|---|---|---|---|
| MCTS | 1e-4, the ports' measured error | 1,630 | 399 | 26 | **0** | 0 of 561 |
| MCTS | 1e-2 | 1,630 | 399 | 320 | 41 | 30 of 561 |
| MCTS | 0.2, the control | 1,630 | 399 | 796 | 126 | 56 of 561 |
| Retro\* | 1e-4, the ports' measured error | 2,139 | 471 | 883 | **1** | 1 of 661 |
| Retro\* | 1e-2 | 2,139 | 471 | 1,765 | 24 | 4 of 661 |
| Retro\* | 0.2, the control | 2,139 | 471 | 1,951 | 211 | 73 of 661 |

Forty seeds make 33 tables for Retro\*: the seven with an unreadable outcome
are left out, because that planner's `canonicalize_smiles` raises where MCTS's
skips, and one such outcome ends every search that reaches it.

Read with four cautions, because this is the measurement most easily
over-read:

- **The two planners are not alike, and Retro\* is the sensitive one.** At the
  ports' measured error MCTS's order of expansion changed at 26 of 1,630
  budgets and Retro\*'s at 883 of 2,139. MCTS's selection ignores the model
  score until a terminal has been found beneath a reaction; Retro\* turns the
  score into a cost at once and always expands the cheapest chemical in the
  whole tree, so two costs a ten-thousandth apart swap places freely.
- **For Retro\*, a route did move at the measured error.** Once: one budget
  of 2,139, on one table of 33, with no exact tie involved and while the
  search was partial. So the amplification claim is *refuted* for that
  planner, in the way the claim was always allowed to be: it is the
  measurement. It is the first evidence that `Routes` cannot be an exact
  claim once the port's own scores drive a budget-bounded Retro\* search, and
  it puts a number on how often: rarely, and not never.
- **For MCTS, only exact ties moved.** Every one of its 26 order changes at
  1e-4 is on a table with exactly tied scores, which *any* perturbation
  breaks; on tables without them nothing moved, and no route changed
  anywhere. An earlier draft of the generator did produce one tied table
  where a route changed at one budget. Whether real model scores ever tie
  exactly is a question about `retro_template_relevance`, not answered here.
- **These are generated tables.** Forty to a hundred and twenty molecules, a
  few reactions each. A real expansion returns dozens of candidates with
  scores much closer together, so the real rates are more likely higher than
  lower. And it is upstream against upstream throughout: the search's
  sensitivity, not the port's error.

So the named gap of run 37 is closed as far as a table can close it: the
partial regime exists, the instrument can see a route move, and at the ports'
measured error it sees none for MCTS and one for Retro\*. What follows from
that is PLAN phase 5's decision borne out rather than changed — `Routes`
first, and for a budget-bounded search with the port's own scores, routes
compared as a set with a stated tolerance for the occasional one, not as an
identity. What is still not measured is the same question under a real
model's score distribution, which needs recorded real expansions rather than
a larger generator.

## The two leaf models the search calls

```
nix run ./verify# -- experiment run askcos verify/experiments/scscore_matches.py
nix run ./verify# -- experiment run askcos verify/experiments/fast_filter_matches.py
```

These are the first comparisons where both arms are whole reimplementations
and no library underneath them is shared: upstream's own service in its own
conda environment against a Rust port in wasm, with fingerprints from the
Emscripten RDKit. Neither needs anything else up, so they are the cheapest
experiments here — about five minutes once the stack is warm.

Three things they do that the earlier experiments did not, each one a lesson
from a fault found in this repository's own instruments:

- **Upstream is compared with itself first.** Both modules implement their
  forward pass twice, once per route, and `expand_one` calls the batch one.
  Measured, upstream disagrees with itself by 4.3e-7 (scscore) and 8.9e-7
  (fast_filter) — the same order as the ports disagree with upstream. So
  exact equality was never on offer from either side, and a comparison
  demanding it would have refuted upstream against upstream.
- **The comparison is asked whether it works before anything is deployed.**
  The first stage runs the whole judgement over a fixture: an implementation
  against itself must confirm, a moved score must refute, a wrong fingerprint
  must not be compared at all. It needs no fermenter and takes under a second.
- **fast_filter judges the decision, not the number.** `expand_one` compares
  the score with a threshold, so `passes` is a claim of its own, judged before
  the scores: a score can move by less than the tolerance and still cross the
  threshold. The recordings also carry how close the nearest reaction came to
  the threshold (5.3e-4 in run 33), because a claim that could not have
  failed should not read like one that survived a test.

`docs/equivalence/scscore.md` and `docs/equivalence/fast_filter.md` carry the
numbers and what was set aside.

## One expansion, replayed

```
nix run ./verify# -- experiment run askcos verify/experiments/expand_one_matches.py
```

`expand_one` is not arithmetic, it is **orchestration**: canonicalise, ask
each retro backend, dedup against two ban lists, filter on plausibility,
price every fragment, score, rerank, renumber. So this experiment is built
the other way around from the two above. Upstream runs the expansion with its
six callees patched to record what they answered, and the port replays
exactly those answers. Every number is then an *input* on both sides, and a
difference is the reshaping with nowhere else to hide.

The alternative — letting the port call the models itself — would leave every
difference free to be a model answering twice inside its own tolerance. The
retro model's claim is "within 1e-4", and 1e-4 on a model score is enough to
reorder two adjacent precursors and renumber every rank below them. Same seam
as the tree-search experiment above, one level down.

Four things worth knowing before reading a run of it:

- **A hole in the recording is not a finding.** Upstream's own clients
  swallow their failures — the pricer answers `0.0` for a connection error
  exactly as for a catalogue miss — so a recording that is merely *short*
  would look like a service answering neutrally. The port instead refuses the
  request and names what it asked for and did not find; those molecules are
  reported and excluded from every claim.
- **Both arms must be on the same recording.** The comparison hashes the
  callees file and refuses to claim anything if the two digests differ, along
  with two other vacuities: nothing both arms answered usably, and a corpus
  of nothing but dead ends.
- **The tolerance is relative.** The relevance heuristic divides a shape
  penalty by a model score, so its values span about -0.001 to -5e4. The
  replayed numbers carry no tolerance at all.
- **The port's arm is debugged locally, not inside a run.** `nix build
  .#checks.<system>.expand-one-smoke` writes the fixture recording, runs the
  real runner and checks the answers in seconds. It is also where the
  recording format is written down for both languages — `nix/expand_one/
  fixture.mjs` is read by the check and matched, field for field, by
  `nix/golden/record_expand_one.py` and `modules/expand_one/src/recorded.rs`.

That last one earned itself immediately. Run 52 refuted `properties` on 30 of
72 outcomes, all of them one bit out, in numbers neither arm computes: a
genuine port bug, `serde_json` parsing floats without `float_roundtrip`.
Reproducing it took seconds locally once the lens had pointed at it.
`docs/equivalence/expand_one.md` carries the numbers and the gaps.

## One expansion, live

`expand_one_matches.py` has a third arm. After upstream has been recorded and
the port has replayed that recording, the stages `catalogue` and `lived`
write the buyables as the slim Parquet the tab reads and run
`nix run .#live-expand-run` over the same corpus: the port expanding with its
own chemistry, models and catalogue, nothing replayed. It leaves the same two
files upstream's recorder does, answers and `callees.jsonl`, and
`askcos_verify/live.py` judges them in two layers: each kind of callee over
the questions both arms asked it, then which precursors survived.

The live claims are printed as `live_claim=` and stored under `live` in the
report. They do not move the experiment's own verdict, which is still the
replay's: a live difference is a fact about the composition, and the replay
is what says the orchestration is right.

Run 61 confirmed every leaf and found two differences that are not rounding:
upstream's retro service failed on two molecules, and precursors that tie
exactly come out in a different order. `docs/equivalence/live_expand_one.md`
has both. The second is now a claim of its own, `order`.

## A search over the port's own expansions

`askcos-verify crossed` is `fuzz` with the generated table replaced by what
the port actually found. It runs the port's live search for each target
(`nix run .#live-search-run`), takes the expansions out of the finished
recording as the table, and runs upstream's planner over that table at every
budget. Where upstream asks for a molecule the table lacks, the port's
services are asked (`nix run .#live-world-run`) and the search is run again,
up to eight rounds.

```
nix run ./verify# -- crossed mcts --catalogue buyables-slim.parquet \
    --targets corpus/crossed.txt --budget 20 --out crossed.json
```

A hole in the base table on the first round means upstream's planner wanted
an expansion the port's search never asked for, and refutes agreement
whatever the rest says. Price and popularity asks are not that: on a machine
whose RDKit is not upstream's they are mostly the same molecule spelled
differently, and are counted as `respelled_by_upstream`.

On the laptop, MCTS, six targets, budgets to 20: 480 of 480 searches agree
with no score difference; a jitter of 1e-4 changed the order found at 13 of
120 budgets and the routes at 2. Retro\* does not run there, because RDKit
2026 cannot read some of the precursors and upstream's Retro\* raises on
them. Both want the fermenter.

On the fermenter (`experiments/search_live_matches.py`, run 69, nothing read
from the memo): MCTS agrees on 1,200 of 1,200 searches and Retro\* on 100 of
100, with no score difference and nothing respelled. End to end against
upstream's whole stack, 48 of 48 searches explored the same chemicals and
reactions and 46 listed the same routes. `docs/equivalence/live_search.md`
has the two that differ and why.

## A search in a tab

`experiments/tab_search_matches.py` does not ask upstream anything. It runs
the same searches three ways with the port: in headless chromium
(`nix run .#browser-runtime`, the page asked in upstream's `MCTSInput` and
polled as upstream's frontend polls), under node (`live-search-run`), and by
replaying the state file the tab saved with the crates alone
(`nix run .#state-replay`). Two claims: the state file replays to the tab's
digest, and each search's answer has the same content in the tab as under
node. `--param budget=3` is a ten-minute pre-flight.

Run 71, 12 targets at 30 iterations: both confirmed, 12 of 12 and 346
expansions. `docs/equivalence/tab_search.md` has the times.

The stage names carry the commit and the seed and not the budget. Run 71
(30 iterations) followed run 70 (3) at one commit and every stage ran
again, because none of this experiment's stages is declared
`checkpoint=True`. If one ever is, the budget has to go into its name first.

## Upstream's frontend in a tab

`experiments/tree_builder_in_tab.py` drives the site (`nix run .#browser-site`:
upstream's frontend with the runtime behind it) in headless chromium as a
person would: a target typed in, One Step, Build Tree, the result opened in
the Tree Explorer. `nix/frontend/drive.js` is injected by the driver and is
not part of what is served. Four claims: One Step draws precursors; the Tree
Explorer shows the trees the saved result holds; an unported path is a 501
that names itself; the page's state file replays to its digest. `--param
target=<smiles>` picks the molecule.

Run 74 confirmed all four. `docs/equivalence/frontend.md` has what each
route answers and where that is less than upstream's.

## A session saved and loaded

`experiments/session_survives.py` runs the driver twice
(`nix run .#browser-session -- save ...`, then `... load ...`), each with a
browser of its own. The first searches from the Tree Builder inside the
shell at `/amnesic/` and saves; the second, started from nothing, loads the
file and opens the result. Two claims: the second shows what the first
showed, to the same digest; and the second never loads the runtime's live
part. `nix/frontend/drive_session.js` is the injected script.

Run 77 confirmed both. Run 75 did not get as far as a page: the injected
script runs before the page's own, and asked for the shell before it
existed. `docs/equivalence/session.md` has the figures.

## The site from another machine

Not an experiment: the browser is on a laptop and the harness runs on the
VM. `nix run .#lan-serve` on the VM serves the site over HTTPS with the
isolation headers, a forward on the VM's host gives it an address on the
network, and `nix run .#lan-drive` on the laptop runs the session driver
against it with every hostname unresolvable, listing each request the page
makes. `nix/browser/headless.mjs --origin` is what makes the driver usable
against a page it does not serve. `docs/equivalence/lan.md` has the result.

## The frontend's routes, against upstream's gateway

`experiments/gateway_routes_match.py` asks upstream's gateway and the port
(`nix run .#live-gateway-ask`) the steps in `askcos_verify/routes.py` and
lists every path at which two answers differ. A step declares what it
ignores and what it documents as different; anything else refutes, and so
does a documented difference that is not found. To add a route: add a step,
run, and read what differs before declaring anything. Runs 78 and 79
refuted; run 80 confirmed. `docs/equivalence/routes.md` has the table.

## Iterating without paying for everything again

A stage is named by the commit it ran at, so a commit that only changes how
two answers are compared used to send upstream through every search again.
`askcos_verify/memo.py` keeps the three expensive things under the hash of
what made each one:

| Kept | Under |
|---|---|
| one target's sweep through upstream's planner, in process | the planner environment's derivation, the recorder script, the cases (which carry the whole world) |
| the port's live search, and what it fills in for upstream | the runner's derivation, the catalogue's bytes, the cases |
| one search through upstream's stack | the stack's key, the seed's key, the request |

A change to the port's Rust moves the port's entries and leaves upstream's. A
change to a lens, a test or a document moves nothing, and the run takes
minutes. A search that failed, or that answered over a failure upstream logged
and carried on from, is not kept, so the next run does exactly those again.
Comparing and judging are never kept.

A key holds what was thought of. If something changes an answer without
changing its key, a kept answer goes on agreeing with itself. So every report
says how much was recomputed (`recomputed`), and a result is taken from a run
that read nothing:

```
nix run ./verify# -- experiment run askcos verify/experiments/search_live_matches.py --param fresh=true
```

Only `search_live_matches.py` uses this so far.

## The data, and why a fermenter can be deleted

```
nix run ./verify# -- data ls                   # what upstream publishes, and what we hold
nix run ./verify# -- data fetch --profile all  # once, to the drive on this machine
nix run ./verify# -- data ls --verify          # re-read every file, check its sha256
```

A fermenter is working memory: code comes from this repo, software from nix,
weights from `nix/weights`, and everything else that must survive a session
lives on a drive attached to *this* laptop (`/Volumes/Extreme/askcos-stash`,
or `$ASKCOS_STASH`). Deleting a fermenter should cost minutes of copying, never
another download. `askcos_verify/datasets.py` is that store.

Upstream's twenty seed files come to 776 MB — small, because the weights are
not among them. Each lands under its own upstream name with a sidecar saying
where it came from, how big it was and its sha256. Upstream publishes no
checksums, so the first fetch establishes one and later runs check against it.
With the drive detached, every command says so rather than quietly creating an
empty stash and fetching it all again.

The manifest records each file's licence tier — `open`, `noncommercial`,
`vendor`, `unverified`, and `byo` for what nobody hosts for us. Nothing is
gated on it today, because running upstream locally is not redistribution; it
is recorded because the amnesic UI's enabled-datasets switch will act on it.

## The reference data as a blob

```
nix run ./verify# -- experiment run askcos verify/experiments/export_refdata.py
```

A chore, not a comparison. It stands Mongo up, reads what it holds, and puts it
on the shelf as one content-addressed blob, with a claim under a key derived
from the collections and their counts — so a second run, on this fermenter or
another, finds the ref instead of dumping again. That blob is the `data: Ref`
both arms can be required to start from, which is what makes "they started from
the same data" a checkable statement rather than a hope about two fetches.

**What it exports today is almost nothing**, and that is a fact about the
fermenter rather than about the chore: Mongo starts empty, template relevance
takes its templates from the weights, and the first real export came to 943
bytes of the gateway's own configuration. Seeding Mongo with upstream's data
archive is a fetch of gigabytes through the attach and a decision about which
of it this comparison needs. The mechanism
is exercised and the key is stable — the gateway's call log is deliberately
left out, because reference data cannot include a record of who read it.

## How the stack gets built

Upstream's processes are the launchers this repo's *own* flake already builds
(`nix/upstream/`), and the list of what exists comes from the flake as data
(`nix build .#upstream-specs`), so a module added upstream appears here without
this directory changing. A deployment records the commit it was built from and
each launcher's store path; `stack show` prints it.

`$ASKCOS_AMNESIC_STATE` on the VM is a directory on the btrfs volume, and
upstream puts both its conda environments and Mongo's dbpath under it. So one
snapshot captures the slow-to-make state in full, and a restore puts back a
consistent pair.

The deployment record (`stack.json`) is on that volume too, and that is the
whole of a fix worth remembering. It used to sit beside the fermenter's own
state, where no snapshot reached it — so a restore could roll the
environments back to one experiment's checkpoint while the workload stayed
whatever had been deployed most recently. Run 34 asked for the tree-search
stack, got its volume restored, and started `fast_filter`, because run 33 had
deployed that; it then waited the full hour for three services nobody had
started. A record that names launchers living on the volume has to travel
with the volume. The moment of silence is covered twice now: by where the
record lives, and by `wait_until_up`, which treats a module the board has
never heard of as absent rather than slow.

## Layout

```
flake.nix            ferment (pinned) + nixpkgs; the client CLI, the VM's envs
askcos_verify/
  settings.py        config defaults, ports, where things live on the VM
  cli.py             create, attach, stack up/down, tab, experiment, board, fuzz
  server.py          the VM's server: ferment's app, /askcos/stack, /gateway
  agent.py           the workload agent: the volume, process-compose
  stack.py           what runs: the launchers, from the flake's own data
  lenses.py          what "the same answer" means, and why, with the evidence
  cut.py             the cumulative-probability cut, and what deciding it rests on
  trees.py           what "the same tree search" means, and which bound stopped it
  complexity.py      what "the same synthetic complexity" means (scscore)
  plausibility.py    what "the same plausibility" means, and why the decision is the claim
  implementations.py one interface over either implementation, so a run can ask about itself
  seed.py            loading upstream's reference data, and clearing it first
  expander.py        the one-step model as a table, served where the gateway looks
  tables.py          generated tables: many small worlds, each a hash of its seed
  fuzz.py            both planners over those tables at every budget, and what was found
  compare.py         the claims a run makes, judged into verdicts
  refdata.py         Mongo's contents as one blob, and what it is keyed on
  datasets.py        upstream's seed data, and the stash that outlives a fermenter
  stages.py          the stages the experiments share, so checkpoints are reused
experiments/
  templ_rel_matches.py   both arms over one corpus, cheapest stage first
  tree_search_matches.py one search, twice, with the table as the expander
  scscore_matches.py     synthetic complexity, both of upstream's routes and the port
  fast_filter_matches.py plausibility: the same decision, not just the same number
  export_refdata.py      the chore: the reference data onto the shelf
vm/bootstrap.sh      runs on the VM after a push: build, then start two units
```

Still to come: the reference data itself, so `export_refdata` has something
worth exporting and both arms can be required to start from one blob; and the
port's own tree search, whose arm `tree_search_matches` already names.

## Working on it

```
nix develop ./verify         # the server env, ruff, ssh
python -m askcos_verify.cli --help
ruff check askcos_verify --select E,W,F,I,UP,B,SIM --line-length 120
```

`fermenter deploy NAME` pushes this checkout and restarts the VM's units, so an
edit here is one command away from running there. `--ferment-src ~/src/ferment`
pushes a ferment checkout too, for co-developing the two.

**Type-check an experiment script before deploying it.** The fermenter runs
`ruff` *and* `ty` over the script it is handed and refuses to run one that
fails either, so a type error costs a deploy and a submit to find out:

```
nix develop ./verify -c ty check experiments/<name>.py
```

Run 39 was spent on four of them. The usual cause is a stage returning
`dict[str, object]`: a stage's value crosses a process boundary as JSON and
comes back typed only if something says what the type is, so return a small
`BaseModel` instead and read its attributes. The wider tree, tests included,
has diagnostics that predate this and are not gated — the gate is the script.

**A stage's output must live where that stage's own reuse rule is true.** A
checkpoint is a snapshot of the workload's volume, and every run restores an
earlier one to get back to the seeded state. So a stage keyed on something
other than the stack -- the buyables conversion is keyed on the seed digest
and its own source -- will be *reused* by a later run whose rollback has
already deleted whatever it wrote on the volume. Run 45 met that: two paths
came back from the cache and neither file existed. Outputs that outlive a
rollback go under `state/`, beside the recordings; the volume is for what a
checkpoint is a snapshot *of*.

**A failed command waits for an attach only if it failed to fetch.** A stage
that runs `nix build` or `nix run` goes through `stages.run_fetching`, which
tries the command, and on failure with nobody attached has to decide whether
an attach would help. It waits only when the output has a line that reads
like a host not reached (`stages.FETCH_FAILURES`), says in the log which line
that was, and gives up after 30 minutes (`ASKCOS_VERIFY_ATTACH_WAIT`, in
seconds). Any other failure is raised at once, with `failed: ... not for want
of an attach` in the log. It used to wait on every failure, without limit:
run 75's page threw in its first second while the attach happened to be
down, and the run sat for nine hours looking like a long search. The list of
signs is a guess at what nix and curl print; a fetch failure worded some
other way now fails the run where it used to wait, and belongs on the list.

**An arm that builds something needs the hosts it fetches from.** The VM has
no egress of its own, so a stage that runs `nix build` or `nix run` needs an
attached client *and* every host it fetches from on that client's `outbound`
list (`~/.config/ferment/config.toml`, see ../docs/fermenter.md). The attach re-reads
that list while it is held and says when it changes, so adding a host and
re-submitting is enough. It was not always: an attach used to enforce the list
it started with, and one left running under `nohup` for three days refused a
newly added host with `curl: (22) ... 403`, which looks exactly like a host
that was never added. Two things now say whose list refused: the 403's body
names the proxy's pid and when it started carrying, and a second `attach` to
the same fermenter is told the pid of the first instead of failing on the
port. One attach per fermenter is the rule; start it where you can see it. The pricer's `port`
and `tab` arms need `extensions.duckdb.org`, because Parquet is an autoloaded
extension at this duckdb-wasm version and `nix/duckdb` pins it rather than
letting it be fetched at runtime. A missing entry shows up in those stages and
nowhere else: the arms before them build nothing. Neither arm fetches it at
*run* time — the node one finds it under HOME, the page serves it from its own
origin — so the host is needed to build the pin, not to use it.

**Pre-flight an arm that needs a browser.** `tab pricer NAME` serves the
pricer page in the VM, drives it in headless chromium and brings its answers
back, over the six-row fixture the page ships: no Mongo, no catalogue to
build, seconds. Whether chromium, the worker and the extension-over-HTTP work
on that machine is not something the arm's code can be read for, and finding
out inside a run costs the forty minutes the upstream arm spends re-recording
whenever the deployed commit moves. `tab digest NAME` is the same idea for the
retro page.

**A new module under `askcos_verify` needs a deploy before the script that
imports it will run.** The script is sent per run; the package it imports is
the pushed checkout, so `ty` on the fermenter reports `Module askcos_verify
has no member <yours>` and the run is refused before anything starts. Run 41
was that, which is the gate working — but a local `ty check` cannot catch it,
because locally the module is there. `fermenter deploy NAME`, then submit.
