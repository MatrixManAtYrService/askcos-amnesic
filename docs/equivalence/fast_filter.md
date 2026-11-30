# `fast_filter`

**Headline: every one of 287 reactions is kept or discarded alike, and the
scores are within 3.9e-6 of the running service. Upstream's own two routes
differ by 8.9e-7.** The claim that matters is the first one: `expand_one`
compares this score with a threshold, so agreement about the *decision* is
agreement about which tree a search explores.

## What replaces what

| Upstream | In the tab |
|---|---|
| `fast_filter.py`: a TensorFlow 2.7 Keras SavedModel, 56 MB, served by `fast_filter_server.py` | a Rust crate (`modules/fast_filter`) compiled to WASM; the build writes the checkpoint's arrays out unchanged |
| the fingerprint: RDKit Morgan, radius 2, 2048 bits, **no** chirality, **no** features | the WASM chemistry module, see [chemistry.md](chemistry.md) |

**Ported, whole** — and PLAN.md expected a conversion. Two things changed it:

1. `tf2onnx` segfaults on import on aarch64-darwin (nixpkgs marks it
   `badPlatforms`), so the conversion derivation could not build on the
   development laptop, and the browser bundle, which would take the `.onnx` as
   an input, would have become linux-only with it.
2. The graph read node by node is eleven matmuls and two activations, with no
   custom ops and no control flow:

```text
  h = elu(pfp @ W_product + b)                      2048 -> 1024
  for each of 5 highway blocks:
      t = elu(h @ W_transform + b)
      g = sigmoid(h @ W_gate + b)
      h = t * g + h * (1 - g)
  e = elu(rxnfp @ W_reaction + b)                   2048 -> 1024
  out = sigmoid(dot(h, e) * W_out + b_out)
```

TensorFlow remains a build input, because reading the checkpoint is its job —
but it builds on both platforms and `tf2onnx` does not.

Note the fingerprint: 2048 bits **without** chirality is this model's setting,
and scscore's is 1024 **with**. One shared helper would get one of them wrong
and still look right, so each arm is checked against the constants in
upstream's own source rather than against the other arm.

## The claims, in the order they are judged

1. **Arithmetic**: given the same two fingerprints, the port and TensorFlow
   give the same score. Checked first and separately, because upstream's
   service returns a score and never a fingerprint — so if the reactions
   disagree and the probes agree, the difference is in the fingerprinting.
2. **Passes**: given the same reaction, both arms keep it or both discard it
   at the threshold. **This is the claim that matters**, and it is not implied
   by the next one: a score can move by less than the score tolerance and
   still cross the threshold, and a score can differ in the sixth decimal
   everywhere without moving a single decision.
3. **Scored**: given the same reaction, the same score within tolerance.

## The bound, and why it is that size

Run 33, on x86_64, over the 287 reactions of `corpus/fast_filter.txt`:

| Compared | `passes` | worst score difference |
|---|---|---|
| upstream's `/fast_filter_evaluate` against its own `/fast_filter_evaluate_batch` | identical, 287/287 | **8.94e-7** |
| upstream's single route against the port | identical, 287/287 | 3.87e-6 |
| upstream's **batch** route against the port | identical, 287/287 | 3.10e-6 |
| the port against TensorFlow, on 291 fixed fingerprint pairs | — | 3.87e-6 on x86_64-linux, 3.52e-6 on aarch64-darwin |

The trunk is f32 and TensorFlow sums it through Eigen, which blocks and
vectorises as it sees fit and computes `exp` with its own polynomial rather
than libm's. There is an `exp` in every one of the eleven activations, which
is why this model's gap is about five times scscore's 5.2e-7. The tolerance is
1e-5.

Two readings of "the same as upstream", as with scscore — and here they point
the other way: **the port is closer to the batch route than to the single
one**, and the batch route is the one `expand_one` calls. So the number that
will matter when the search is ported is the better of the two, which is worth
having measured rather than assumed.

### How much room the decision claim had

`passes` agreeing is only informative if the two arms could have disagreed.
The nearest reaction in this corpus sits **5.3e-4** from the threshold: 53
times the score tolerance, and 136 times the port's worst actual difference.
So the claim has real headroom without being unreachable — a port a few
hundred times worse than this one would start flipping decisions, and the
recordings carry the margin so a future run cannot quietly lose it.

## Three behaviours reproduced on purpose

Each is pinned by a unit test, and none is visible from the weights.

- **A SMILES RDKit cannot read scores about 1.0** — the *top* of the range.
  `mol_smi_to_morgan_fp` catches the failure and returns the zero vector, and
  this network's output for the zero input saturates upwards. So a filter that
  cannot read its input passes everything rather than rejecting it, which is
  the opposite of scscore (where an unreadable molecule scores 0.0, below the
  model's range, and stands out). A port that raised instead would be more
  sensible and less equivalent. 0 of the 287 reactions hit this.
- **The two inputs are not interchangeable.** The product's fingerprint feeds
  the highway trunk and `pfp - rfp` feeds the other tower, so crossing them
  produces plausible numbers for every reaction. The probes are stored as the
  two *molecule* fingerprints rather than the two model inputs, so a crossed
  port fails the probe check instead of failing only against the service.
- **Agents are ignored.** `evaluate_batch` splits a reaction SMILES on `>`
  into three and uses the first and the last.

The activation is **ELU**, not the ReLU scscore uses, and TensorFlow computes
it as `exp(x) - 1` rather than `expm1`, so the cancellation near zero is part
of upstream's arithmetic and is reproduced.

## Over what

- 287 reactions, `corpus/fast_filter.txt`: not invented, but what upstream's
  own `retro_template_relevance` proposed for the 76 molecules of
  `corpus/template_relevance.txt`, taken from `golden/`. These are the
  reactions `tree_search_expand_one` would put to the filter on the path this
  repository is reproducing. 129 of them pass the threshold in all three arms,
  so the corpus exercises both answers.
- 291 probe fingerprint pairs, scored by TensorFlow itself at batch size 1,
  shipped by the weights derivation and checked in `nix flake check`.
- Upstream ran on x86_64-linux at upstream's own pins; the port's arm ran on
  the same machine, as WASM under node.

### Why the probes are fingerprints of real reactions

Random bit vectors at a realistic density score **exactly** 0.0 or 1.0 here:
measured, 1995 of 2000. A saturated probe passes for free, because the sigmoid
swallows every difference in the trunk before it reaches the number being
compared — so a probe set built from random fingerprints would look like a
hundred checks and work like none. Real reactions land across the range: 262 of
the 291 are strictly inside it, the count is written into `probes.json`,
the crate's test asserts it, and a comparison where it is zero is refused
rather than believed.

`weights.bin` is the same on both platforms; `probes.json` is not, because its
scores come from that machine's TensorFlow. Only `weights.bin` can be bundled
as a fixed artifact — the same split as scscore's, for the same reason.

## What was set aside

Nothing. No reaction, score or decision was excluded from the 287.

## Why the check can fail

`verify/tests/test_plausibility.py` holds the negative tests, and the
experiment re-runs five of them against a fixture before it touches the box:

- a score past the tolerance is refuted, and named;
- **a score that moves by less than the tolerance but crosses the threshold is
  refuted as a `passes` difference, while the scores stay confirmed** — so the
  report says which of the two it was;
- a fingerprint that is not upstream's constants makes the comparison refuse,
  checked per arm, so two arms wrong alike cannot confirm each other — and
  scscore's 1024-bit chiral fingerprint is one of the cases tested;
- a threshold the two arms do not share is refused: it is a different
  question, not a disagreement;
- a probe set where **every** probe saturated is refused rather than believed.

## What is not covered

- **The browser.** The port's arm is the WASM module under node, which loads
  the same two modules a page would and nothing else.
- **`/filter_with_threshold`.** Upstream's third route applies the threshold
  server-side; this comparison applies it to both arms' scores instead, which
  is what `expand_one` does.
- **The gateway's wrapper**, as a separate claim from the module's own routes.
- **Reactions outside the corpus**, and in particular reactions upstream's
  retro model would never propose. 0 unreadable molecules here says both
  RDKits read all 287; it says nothing about a SMILES neither has seen.

## Re-run it

```
nix flake check                                      # the 291 probes, native and WASM
nix run .#fast-filter-run -- <corpus> <out.json>     # the port's scores for a corpus
nix run ./verify# -- experiment run askcos verify/experiments/fast_filter_matches.py
```
