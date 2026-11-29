# `scscore`

**Headline: within 6.3e-7 of upstream's arithmetic, on a score that runs 1 to
5. Not yet compared against the running service.** The arithmetic is settled;
whether the same molecule reaches it through the same fingerprint is the open
half.

## What replaces what

| Upstream | In the tab |
|---|---|
| `scscore.py`: a pickle of numpy arrays, a matmul, ReLU between layers, a scaled sigmoid | a Rust crate (`modules/scscore`) compiled to WASM; the build writes the pickle's arrays out unchanged |
| the fingerprint: RDKit Morgan, radius 2, 1024 bits, with chirality | the WASM chemistry module, see [chemistry.md](chemistry.md) |

**Ported, whole.** There is no ONNX and no inference runtime: the entire
model is reimplemented, so this is the first component where a difference has
nowhere else to come from.

## The claims, in the order they are judged

1. **Arithmetic**: given the same fingerprint, the port and upstream's numpy
   give the same score.
2. **Parsed**: given the same SMILES, both sides accept or reject it alike.
   Judged before scores because upstream returns 0.0 for an empty
   fingerprint, below the model's range, so a parsing disagreement would
   otherwise look like a large score difference.
3. **Scored**: given the same SMILES, the same score within tolerance.

## The bound, and why it is that size

| | Tolerance | Measured |
|---|---|---|
| Claim 1, arithmetic | 1e-6 | 6.3e-7 worst, over 204 probe fingerprints; native and WASM builds give the identical figure |
| Claims 2 and 3, service | 1e-6 | not yet run |

The hidden layers are f32 and upstream sums them through `np.dot`, which is
BLAS, which blocks and vectorises in an order of its own. Upstream's own
score therefore moves with its BLAS build and its CPU, and bit-equality is not
available from either side. 1e-6 on a 1-to-5 score is far below anything a
ranking could notice.

## Three behaviours reproduced on purpose

None is visible from the weights, and each would exceed the tolerance if
"fixed". Each is pinned by a unit test.

- The sigmoid is **clamped** to exactly 0 below −10 and exactly 1 above 10.
  A true sigmoid differs by about 4.5e-5 there.
- An **all-zero fingerprint scores 0.0**, not the model's floor of 1.0. That
  is how an unparseable SMILES comes back.
- A **multi-component SMILES scores the maximum** over its components.

## Over what

- 204 probe fingerprints with the scores upstream's numpy gives them, shipped
  by the weights derivation and checked in `nix flake check`.
- The reference for claim 1 is upstream's arithmetic transcribed from its
  source and run on the real weights. That is independent of the port, but it
  is not the service.

## What is not covered

- **The service comparison.** `verify/experiments/scscore_matches.py` is
  written, refuses mismatched corpora and fingerprint parameters before
  judging anything, and has been checked against the port's own recording of
  76 molecules (self-comparison confirms, a moved score is refuted). It has
  not yet run with upstream's `scscore` service as the other arm.
- **The 1024-bit fingerprint against upstream's.** The chemistry page's
  76/76 is for template relevance's 2048-bit fingerprint. Upstream's service
  returns a score and never its fingerprint, so this can only be shown
  through claim 3.
- The batch endpoint.

## Re-run it

```
nix flake check                                   # the 204 probes, native and WASM
nix run .#scscore-run -- <corpus> <out.json>      # the port's scores for a corpus
nix run ./verify# -- experiment run askcos verify/experiments/scscore_matches.py
```
