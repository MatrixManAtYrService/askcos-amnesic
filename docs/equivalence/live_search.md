# A search, live: the port against upstream's whole stack

> **Times.** Any time on this page taken on the fermenter before 2026-12-08
> is slow by about seven times: its CPU was held at 500 MHz
> ([the index](README.md#times-taken-on-the-fermenter) says what was
> measured). Laptop times and every agreement result stand.

**Headline: over 12 targets at four budgets the port, with nothing of
upstream's in the loop, explored the same chemicals and the same reactions
as upstream's running stack in all 48 searches, and listed the same routes
in 46. The other two are one target at a 200-route cap, where two routes
upstream's filter scores exactly equal are one float32 step apart in the
port's. Upstream's own planner, run over the port's expansions, agrees with
the port's in all 1,300 searches that ran, with no score difference.**

[live_expand_one.md](live_expand_one.md) composed the port's pieces for one
step. This page is the same composition under a planner: every expansion a
search asks for is answered by the port's chemistry, models and catalogue,
and the routes that come out are compared with what upstream's gateway
returns for the same request.

## What replaces what

| Upstream | Here |
|---|---|
| `tree_search_mcts` and `tree_search_retro_star` behind the gateway, calling `expand_one` over HTTP | `web/runtime/search.mjs`: the `mcts` and `retro_star` crates run to a fixed point over a recording that starts empty, each missing expansion filled by `web/runtime/expand.mjs` |
| RDKit 2020.09.5 in the model services, 2026.3.6 in the planners | two chemistry modules, one per question: `nix/chem` at 2021.03.5 for what a model is asked, at 2026.03.6 for what a planner is asked |
| `rdchiral_cpp` over libstdc++'s `std::unordered_set` | the same C++ over `gnu_order::string_set`, which iterates as libstdc++'s does |

The second and third rows are what this stage changed, and each was measured
before and after.

**Upstream is not on one RDKit, so neither is the port.** A planner
canonicalises every precursor before it becomes a chemical, and drops one it
cannot read. The planners' RDKit and the models' disagree on both: of 13,630
molecules one run's searches met, the old release spelled 1,198 differently
and read 361 the planners' release refuses. With one module, the two arms
named the same chemicals in 1 of 44 searches. With the planners' release
answering the planners' questions, 36 of 48.

**The order of one template's outcomes is libstdc++'s.** `rdchiral_cpp`
returns them in the iteration order of a `std::unordered_set<std::string>`,
which under Emscripten is libc++'s and a different order. Outcomes of one
template tie exactly in `expand_one`'s score, the sort is stable, and a
planner expands children in rank order, so on a partial budget the two arms
went different ways. `nix/chem/gnu_order.hpp` is libstdc++'s table (its
64-bit byte hash, its prime growth policy, where a node goes on insert, erase
and copy) and the build swaps it in for the set. With it, 48 of 48.

## The claims, in the order they are judged

Run 69, x86_64, upstream's stack at upstream's pins, `bkms_metabolic`,
`corpus/crossed.txt`, taken with `fresh=true` so nothing was read from the
memo. It reproduced run 68, which was memoized.

**The planner, over the port's own expansions.** The port searches live;
what its services answered becomes a table; upstream's planner searches that
table in upstream's environment. Both arms read the same expansions, so a
difference would be the planner's. This is the experiment's claim.

| | Searches | Result |
|---|---|---|
| MCTS, budgets 1 to 20 | 1,200 | ✅ agree on every lens (what was asked, explored, joined, the routes, the totals, the tree's scores); worst score difference 0 |
| Retro\* | 100; in 55 more upstream's planner raised and the port refused | ✅ agree on every lens; worst score difference 0 |
| chemicals upstream spelled differently from the port | | 0, both planners (250 before the planners' RDKit) |
| expansions upstream wanted that the port's search never asked for | | 0 |

**End to end.** Upstream's stack answers `/api/tree-search/mcts` with nothing
shared with the port. This is a measurement, not a claim: it is where
rounding, order and upstream's own failures add up.

| | Result |
|---|---|
| searches | 48: 12 targets at budgets 5, 10, 20 and 30; upstream answered all 48 |
| the same chemicals | 48 of 48; 28,813 chemical nodes in both, none in one arm only |
| the same reactions | 48 of 48; 30,003 in both, none in one arm only |
| the same routes | 46 of 48; 1,001 of 1,005 routes in both, 2 only upstream's, 2 only the port's |
| at each target's largest budget | 11 of 12 |

## The two searches that differ

`CCOC(=O)CC(C)=O` at budgets 20 and 30. Both arms hold the same graph, edge
for edge in the same order, and both found more than 200 routes, so both
answers are cut at `max_paths: 200`. Routes are sorted by the product of
their reactions' plausibilities before the cut.

The route at index 199 is where they part. Call upstream's X and the port's
Y; they share every reaction but one.

| | X | Y |
|---|---|---|
| the differing reaction's plausibility, upstream's filter | 1.0 | 1.0 |
| the same, the port's filter | 0.99999988 | 1.0 |
| the route's product, upstream's numbers | 0.8429124407698305 | 0.8429124407698305 |
| the route's product, the port's numbers | 0.84291292 | 0.84291302 |

Upstream's filter saturates both reactions to exactly 1.0 in float32, so X
and Y tie and the stable sort keeps whichever was enumerated first: X. The
port's filter gives one of them the float32 value just below 1.0, so Y sorts
ahead and X falls past the cut. The largest plausibility difference on any
reaction in these searches is 5.4e-7, inside the
[filter's bound](fast_filter.md).

So this is rounding, reaching the answer through a sort and then a cap. It
can only exchange routes whose plausibility products are within the filter's
error of each other, and only when a search finds more routes than
`max_paths`. Below the cap the same rounding reorders near-tied routes in
the list (130 of 200 at the same index here) and loses none.

It is not closed. Closing it would take the port's filter agreeing with
TensorFlow's to the last bit, and upstream's own single and batch routes
through that model differ from each other by 8.9e-7.

## How sensitive a search is to its scores

Measured with upstream's planner alone, over the port's tables, by moving
every score by a relative jitter and searching again. The ports' measured
error on a model score is 2.4e-5.

| Jitter | MCTS: routes changed, of 240 budgets | Retro\*: of 20 |
|---|---|---|
| none (upstream run twice) | 0 | 0 |
| 1e-4 | 2 | 3 |
| 1e-2 | 15 | 15 |
| 0.2 | 35 | 16 |

The experiment states "a jitter of 1e-4 changes nothing" as a prediction and
it is refuted. That is a fact about the planners, upstream's included: a
search is not continuous in its scores. End to end, the scores the port
actually produced changed the routes only at the cap above.

## Upstream, made a better thing to compare against

The stack's per-module request deadlines are removed and the model server's
response timeout raised (`nix/upstream/modules.nix`); nothing else is
changed. With the deadlines in place a slow expansion came back as no
precursors, the planner recorded a dead end, and how many did depended on
the load on the host. The comparison is of answers, not of how long they take.

## Over what

12 targets (`corpus/crossed.txt`), `bkms_metabolic`, the seeded buyables.
MCTS end to end; both planners in the crossing. The run took 14 h 45 min
with nothing kept, nearly all of it upstream's stack searching; the port's
48 searches took a few minutes each on the same VM.

## Why the check can fail

The crossing's lenses are `verify/askcos_verify/fuzz.py`'s, with the tests
that go with them. Each run also plants differences the judge must refute, and
is void if none is (12 refuted for MCTS, 1 for Retro\*). `nix build .#checks.<system>.gnu-order` builds `gnu_order.hpp` with
GCC and runs 2,000 rounds of random inserts, erasures, copies and moves
through it and the real `std::unordered_set`, requiring the same iteration
order after every one; it refuses to compile against any other standard
library. The chemistry check at 2026.03.6 passes rdchiral's 43 cases, two of
them with a stilbene's bond directions written the other way round: the same
molecules, counted as respelled and not hidden.

Before either change, the same experiment reported the differences this page
says are gone: 250 respellings, and the same chemicals in 1 of 44 searches.

## What is not covered

- Any template set but `bkms_metabolic`.
- Retro\* end to end. Only MCTS was put to upstream's stack.
- Why upstream's Retro\* raised on 55 of the crossing's 155 searches. The
  port refused the same 55, which is counted as agreement on a refusal and
  not as a search compared.
- Budgets above 30, and any option but the defaults in
  `verify/askcos_verify/crossed.py`.
- The order routes are listed in, beyond the cap. Routes are compared as a
  set.
- libstdc++ versions other than the one the check ran against. The table's
  layout has been stable for years, and the check fails if it moves.
- A browser. This ran under node, with the WASM a tab would load.
- [live_expand_one.md](live_expand_one.md) has not been re-run since the two
  changes here. Its two findings (tie order, and two molecules upstream
  failed on) are the ones this stage removed the causes of, but that page's
  figures are still run 61's.

## How to re-run it

```
nix run ./verify# -- experiment run askcos verify/experiments/search_live_matches.py --param fresh=true
```

Without `fresh=true` the upstream searches are read from the memo and the
run takes minutes. The port's search alone, on any machine:

```
nix run .#live-search-run -- buyables-slim.parquet cases.jsonl out/ bkms_metabolic
```
