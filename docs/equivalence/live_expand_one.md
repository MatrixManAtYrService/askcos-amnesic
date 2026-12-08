# `expand_one`, live: the port's pieces on each other's output

> **Times.** Any time on this page taken on the fermenter before 2026-12-08
> is slow by about seven times: its CPU was held at 500 MHz
> ([the index](README.md#times-taken-on-the-fermenter) says what was
> measured). Laptop times and every agreement result stand.

**Headline: over 75 molecules the port, expanding with its own chemistry,
models and catalogue, kept the same precursors as upstream's running stack
for the 73 molecules upstream's stack answered, with every leaf inside its
own page's bound. Two things differ and neither is rounding: the order of
precursors upstream scores exactly equal, and two molecules upstream's own
retro service failed on.**

Every other page isolates one component. [expand_one.md](expand_one.md)
replays upstream's recorded callees, so it compares orchestration with
orchestration and no model answers twice. That is how a difference gets a
name, and it is also how a system can pass every check and not work. This
page is the first time the port's templates were applied by the port's
chemistry, filtered by the port's filter, scored by the port's scorer and
priced from the port's Parquet, with nothing of upstream's in the loop.

## What replaces what

| Upstream | Here |
|---|---|
| the gateway's `expand_one` over six HTTP services | `web/runtime/expand.mjs`: the same `modules/expand_one` crate, run to a fixed point over a recording that starts empty |
| the six services | `nix/chem` (RDKit and `rdchiral_cpp` as WASM), `template_relevance` over ONNX Runtime Web 1.24.3 on its CPU backend, the `fast_filter` and `scscore` ports, DuckDB-WASM 1.32.0 over the slim buyables Parquet |

Nothing in the crate changed to run live. It is handed a recording, and where
the recording has no answer it says which answers it is missing. The runtime
fetches those from the services, adds them to the recording, and runs the
crate again, until it finishes: about six rounds for one molecule. What is
left at the end is a complete recording, which replays offline to the same
bytes, so the trace, the cache and the saved state are one file.

## The claims, in the order they are judged

Both arms leave their answers and the recording of what their callees said.
Two recordings of the same questions can be laid side by side, so the leaves
are judged first and the expansion second (`verify/askcos_verify/live.py`).

Run 61, x86_64, upstream's stack at upstream's pins, `bkms_metabolic`,
`corpus/template_relevance.txt`:

| | What it says | Result |
|---|---|---|
| `canonical` | the same canonical SMILES | ✅ 4,460 compared, none differ |
| `retro` | the same results, scores within 1e-4 | ✗ 2 of 4,385: upstream's service answered neither molecule, see below. The rest within bound |
| `plausibility` | within 1e-4 and on the same side of 0.75 | ✅ 4,384 compared, worst 6.4e-6 |
| `scscore` | within 1e-5 | ✅ 2,025 compared, worst 8.8e-7 |
| `price` | the same price | ✅ 2,032 compared, none differ |
| `properties` | the same weights, ring counts and shapes | ✅ 5,994 compared, none differ |
| `precursors` | the same precursor sets survive | ✗ 2 of 75 molecules: the same two |
| `model_scores` | each precursor's model score within 1e-4 per contributing template | ✅ 2,025 compared, worst 2.4e-5 |
| `numerators` | the rerank's numerator, from prices and shapes, the same | ✅ 2,025 compared, worst 3.6e-16 relative |
| order | the same order, except among exact ties | 36 of 75 molecules in the same order; 39 reordered, every swapped pair an exact tie in upstream's own scores |

The order row was reported by run 61 and not yet judged as a claim. It is one
now (`order`), and refutes if any swapped pair differs in the reference's
score at all.

## The two things that differ

**The order of one template's outcomes belongs to a C++ library.**
`rdchiral_cpp` gathers the outcomes of applying one template in a
`std::unordered_set<std::string>` (`rdchiral/reaction.cpp`), and hands them
back in that set's iteration order. That order is a property of the standard
library's string hash and bucket policy: libstdc++ in upstream's conda build,
libc++ in Emscripten's. In the committed retro recordings, 858 of 1,194
templates with more than one outcome return them in a different order in the
tab than in upstream.

It reaches the answer because of how `expand_one` sorts. Outcomes of one
template share a model score, regioisomers share a shape and so a numerator,
and `precursor_score` is one divided by the other: an exact tie. Upstream's
sort is stable, so the tie keeps arrival order, and `precursor_rank` follows.
A tree search expands children in that order, so on a partial budget two
arms can go on to find different routes while every number agrees.

This is not rounding and no tolerance covers it. Upstream's order here is
not chosen by upstream either: a different build of the same service would
give a third. Matching it would mean reproducing 64-bit libstdc++'s hash
table inside the WASM module. When this page was measured that was not
done. It is now (`nix/chem/gnu_order.hpp`), because the end-to-end route
comparison measured the cost: [live_search.md](live_search.md). This page's
figures are still run 61's, from before.

**Upstream's retro service failed on two molecules.** For
`CCC(=O)N(c1ccccc1)C1CCN(C(=O)C(Cc2ccccc2)NC(=O)C2Cc3ccccc3CN2C(=O)C(N)Cc2c(C)cc(O)cc2C)CC1`
and
`O=C1c2ccccc2C(=O)N1CC(CN1C(=O)c2ccccc2C1=O)(C(=O)OCc1ccccc1)C(=O)OCc1ccccc1`
the template relevance service returned a body that was not JSON. Upstream's
`RetroAPI` logs "An error occurred" and carries on with no results, so the
controller reports a dead end. The live arm expanded both, to 252 and 39
precursor sets. Whether upstream fails on these every time or only failed
this time was not determined. Either way the dead end is a failure being
read as chemistry, and the port does not reproduce it.

## The bound, and why it is that size

No new tolerance is introduced. Each leaf is held to the bound on its own
page, and the worst differences seen live are inside them: 2.4e-5 on a model
score against 1e-4, 6.4e-6 on a plausibility against 1e-4, 8.8e-7 on an
scscore against 1e-5. The nearest plausibility to the 0.75 threshold was not
moved across it. Everything that is replayed arithmetic rather than a model
(prices, shapes, weights, the numerator) agrees to rounding.

The tail of the retro model's answer is allowed to differ, as on the retro
page: truncation by cumulative probability is a knife edge, so a result one
arm lacks is set aside only if its score is at or below the lowest score the
other arm kept.

## Over what

76 molecules in the corpus; 75 compared, the atom-mapped one set aside as on
the `expand_one` page. Upstream: 2,025 outcomes, 15 dead ends (two of them
the failures above). Live: 2,316 outcomes over 76, 14 dead ends, none
refused, 424 rounds of the loop.

## What it cost

On the fermenter's VM the live arm took a median 4.5 s per molecule and 34 s
at worst; on an arm64 laptop the same corpus took a median 320 ms. In both,
the filter is the largest part (about three fifths of the time on the VM,
three quarters on the laptop), then the retro model. Nothing here has been
optimised, and none of it has been measured in a browser tab yet.

## Why the check can fail

`verify/tests/test_live.py`: each leaf is refuted by a difference in its own
answers and by no other; a plausibility inside tolerance but across the
threshold refutes; a precursor one arm lost refutes unless the retro tail
explains it; a reordering refutes unless the pair tied exactly; a claim that
could not have failed (nothing shared, nothing priced, nothing on each side
of the threshold) is undecided. Run 61 itself refuted two claims.

## What is not covered

- Any template set but `bkms_metabolic`.
- The reshape of the port's answer into the gateway's response
  (`upstreamResults` in `web/runtime/expand.mjs`): written, not compared.
  `source.template` is null and `attributes` is empty there.
- A price's `properties`, which the live runtime reduces to its `source`.
- A browser. This ran under node, with the same WASM and the same ONNX
  Runtime Web build a tab would load.
- A search. That is [live_search.md](live_search.md).

## How to re-run it

```
nix run ./verify# -- experiment run askcos verify/experiments/expand_one_matches.py
```

The live arm alone, on any machine, over a Parquet of the buyables:

```
nix run .#live-expand-run -- buyables-slim.parquet corpus/template_relevance.txt \
    answers.jsonl callees.jsonl bkms_metabolic
```

`nix build .#checks.<system>.live-expand-smoke` runs it over a fixture
catalogue in the sandbox.
