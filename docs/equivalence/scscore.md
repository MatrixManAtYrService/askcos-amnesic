# `scscore`

> **Times.** Any time on this page taken on the fermenter before 2026-12-08
> is slow by about seven times: its CPU was held at 500 MHz
> ([the index](README.md#times-taken-on-the-fermenter) says what was
> measured). Laptop times and every agreement result stand.

**Headline: the port's scores are within 5.2e-7 of the running service over 76
molecules, and both sides parsed all 76. Upstream's own two routes to the same
score differ by 4.3e-7, so equality was never available from either side and
the claim is a bound.** This is the first component where both arms are whole
reimplementations and there is no shared library underneath to make them agree.

## What replaces what

| Upstream | In the tab |
|---|---|
| `scscore.py`: a pickle of numpy arrays, a matmul, ReLU between layers, a scaled sigmoid | a Rust crate (`modules/scscore`) compiled to WASM; the build writes the pickle's arrays out unchanged |
| the fingerprint: RDKit Morgan, radius 2, 1024 bits, with chirality | the WASM chemistry module, see [chemistry.md](chemistry.md) |

**Ported, whole.** There is no ONNX and no inference runtime: the entire
model is reimplemented, so this is the first component where a difference has
nowhere else to come from.

Note the fingerprint. 1024 bits **with** chirality is this model's setting and
nothing else's — template relevance uses 2048 without it, and `fast_filter`
uses 2048 without it and takes two of them. The width, radius and chirality
flag are carried in the weights' own `meta.json` and read from there by both
the port and the runner, so a model re-converted at another width cannot end
up scored through the wrong fingerprint without the comparison refusing.

## The claims, in the order they are judged

1. **Arithmetic**: given the same fingerprint, the port and upstream's numpy
   give the same score. Checked first, and separately, because upstream's
   service returns a score and never a fingerprint — so if the molecules
   disagree and the probes agree, the difference is in the fingerprinting.
2. **Parsed**: given the same SMILES, both sides accept or reject it alike.
   Judged before scores because upstream returns 0.0 for an empty
   fingerprint, below the model's range, so a parsing disagreement would
   otherwise look like a large score difference.
3. **Scored**: given the same SMILES, the same score within tolerance.

## Which upstream is the reference

Upstream computes this score two ways, and they do not agree with each other:

| Compared | Worst difference |
|---|---|
| upstream's `/scscore` against its own `/scscore_batch` | **4.29e-7** |
| upstream's `/scscore` against the port | 5.2e-7 |
| the port against that machine's numpy, on 204 fixed fingerprints | 5.77e-7 on x86_64-linux, 6.32e-7 on aarch64-darwin |

The single route sums a vector through `np.dot(W.T, x)`; the batch route
pushes a stack through `np.matmul(x, W)`. Both are BLAS, the hidden layers are
f32, and BLAS blocks and vectorises in an order of its own. So **upstream
disagrees with itself by the same order as the port disagrees with upstream**,
and a check demanding equality would have refuted upstream against upstream
before it ever looked at our code.

Two consequences worth stating rather than inheriting:

- The tolerance, 1e-6, is a judgement about what a ranking could notice, not a
  measurement. The three rows above say it cannot be much tighter.
- The claim above is against the **single** route, because that is what
  `/scscore` serves. `tree_search_expand_one` — the only caller on the search
  path — uses the **batch** route. The three figures are close enough that it
  makes no practical difference today, but when the port is wired into a
  ported `expand_one` it should be held to the batch route, and that is a
  deliberate choice rather than whichever route got compared first.

## Three behaviours reproduced on purpose

None is visible from the weights, and each would exceed the tolerance if
"fixed". Each is pinned by a unit test.

- The sigmoid is **clamped** to exactly 0 below −10 and exactly 1 above 10.
  A true sigmoid differs by about 4.5e-5 there. 6 of the 76 molecules land on
  a clamped end in all three arms, where the agreement is exact rather than
  within tolerance — the clamp is the one place this model is bit-equal.
- An **all-zero fingerprint scores 0.0**, not the model's floor of 1.0. That
  is how an unparseable SMILES comes back, and why claim 2 exists.
- A **multi-component SMILES scores the maximum** over its components. The
  runner records each component's score and bits as well as the maximum, so a
  disagreement about a mixture can be attributed to a part.

## Over what

- 76 molecules, `corpus/template_relevance.txt`, the same corpus the
  chemistry and template-relevance pages use. 0 unscored in every arm: both
  RDKit builds parsed all 76.
- 204 probe fingerprints with the scores upstream's numpy gives them, shipped
  by the weights derivation and checked in `nix flake check`.
- Upstream ran on x86_64-linux, at upstream's own pins, stood up by
  `verify/experiments/scscore_matches.py` (run 29, 4m23s). The port's arm ran
  on the same machine, as WASM under node.

### The probes are per-machine; the weights are not

`weights.bin` has the same digest on both platforms (`50c2cb9f…`), because it
is the pickle's arrays written out unchanged. `probes.json` does not
(`1de73c98…` on x86_64-linux, `689677db…` on aarch64-darwin), because its
scores come from that machine's numpy and therefore that machine's BLAS. So
the weights are a fixed artefact that can be bundled, and the probes are a
**recording of the machine the comparison runs on** — which is the right
reference for "does the port match upstream's arithmetic here", and the wrong
thing to check in as a golden. The conversion script says so at the top.

## What was set aside

Nothing. No molecule, score or allowance was excluded from the 76.

## Why the check can fail

`verify/tests/test_complexity.py` holds the negative tests, each one a mistake
that would otherwise arrive as a page of score differences:

- a score moved past the tolerance is refuted, and named;
- a molecule one arm could not parse is refuted as a **parsing** difference,
  and the scores are then not judged at all;
- a fingerprint width or chirality flag that is not upstream's constants makes
  the comparison refuse — checked per arm against the numbers in upstream's
  source, so that two arms wrong in the same way cannot confirm each other;
- two arms that scored different corpora are refused;
- a port whose probe worst has drifted past the tolerance is refused before
  the molecules are looked at.

The experiment also runs a self-equivalence suite with no fermenter: the same
recording through both arms must confirm, a perturbed copy must refute.

## What is not covered

- **The browser.** The port's arm is the WASM module under node, which loads
  the same two modules a page would and nothing else. A page arm is the next
  step; [inference.md](inference.md) measures what the browser adds for the
  ONNX components (5.7e-6 there, and there is no ONNX here).
- **The gateway's `/api/scscore` wrapper.** Compared against the module's own
  routes, not through `askcos2_core`'s dispatch. That is a separate claim.
- **The 1024-bit fingerprint against upstream's, directly.** Upstream's
  service returns a score and never its fingerprint, so this is shown only
  through claim 3 — the probes are what make the arithmetic and the
  fingerprinting separable at all.
- **Molecules outside the corpus.** 76 molecules at 0 unscored says both
  RDKits agree on these; it says nothing about a SMILES neither has seen.

## Re-run it

```
nix flake check                                   # the 204 probes, native and WASM
nix run .#scscore-run -- <corpus> <out.json>      # the port's scores for a corpus
nix run ./verify# -- experiment run askcos verify/experiments/scscore_matches.py
```
