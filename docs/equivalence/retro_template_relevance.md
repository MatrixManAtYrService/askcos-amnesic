# `retro_template_relevance`

**Headline: the same answers for 76 of 76 molecules.** The same templates in
the same order with the same precursors, scores within 1e-4, and exactly one
template set aside at the cumulative-probability cut. Confirmed against the
running upstream service on x86_64.

## What replaces what

| Upstream | In the tab |
|---|---|
| the TorchServe handler: fingerprint, network, ranking, cut, template application | a Rust crate (`modules/template_relevance`) compiled to WASM |
| the network | converted to ONNX, see [inference.md](inference.md) |
| RDKit and `rdchiral_cpp` | compiled, see [chemistry.md](chemistry.md) |

**Ported** for the handler's logic; the other two pages cover what it stands
on. Compared for the `bkms_metabolic` template set only.

## The claims, in the order they are judged

Each is meaningful only if the one before it held.

1. **Provenance**: the logits were computed from the chemistry module's own
   fingerprints, not from a native RDKit the browser will never have.
2. **Model input**: the candidate's fingerprint equals upstream's, recorded
   from inside upstream's own environment. A difference here is a failure.
3. **Answers**: the same templates, in the same rank order, each with the
   same precursors as canonical SMILES; scores within tolerance.

## The bound, and why it is that size

| | Tolerance | Measured |
|---|---|---|
| Scores, port against upstream | 1e-4 | inside it; the ONNX conversion alone accounts for 6.3e-5 on a logit |
| Templates, ranks, precursors | exact | exact, 76/76 |

The tolerance is set by the conversion and cannot honestly be tighter. For
scale: upstream against a fresh recording of itself differs by 0 over 3,376
scores, and upstream on x86_64 against upstream on arm64 by 7e-7.

## What was set aside

**One template, for one molecule.** Upstream's cumulative probability reaches
0.999 one position later than the candidate's, by a margin of 5.3e-8, so
upstream keeps a last template the candidate does not. Both sides are
narrowed to the answers the cut cannot have removed, and what is dropped is
counted. Nothing else is allowed.

## Over what

- 76 molecules, `corpus/template_relevance.txt`.
- As a flake check, against a recording committed in `golden/`.
- As an experiment on x86_64 (`templ_rel_matches`, run 10): upstream's own
  stack at upstream's own pins, including `rdchiral_cpp`, against a headless
  Chromium tab on the same machine. Fingerprints identical 76/76; answers and
  ranks identical after the one template above. That run did not record the
  tab's scores, so the score bound is the flake check's.

## Why the check can fail

`negative-templ-rel` perturbs the recording seven ways (a dropped precursor,
a changed one, swapped ranks, a score past tolerance, an unreachable
precursor, a moved fingerprint bit, missing upstream inputs) and fails unless
every one is rejected. Separately, changing the port's `max_cum_prob` default
from 0.999 to 0.99 passes the unit tests and is caught by both the comparison
and the schema check.

## What is not covered

- The other four template sets: `pistachio`, `pistachio_ringbreaker`,
  `reaxys` (upstream's default) and `reaxys_biocatalysis`.
- Molecules outside a 76-molecule corpus.
- Request options beyond those the corpus exercises.
- One thing worth knowing rather than a gap: through the gateway upstream's
  `maxCumProb` defaults to 0.995, while the handler's own default is 0.999.

## Re-run it

```
nix run .#compare-templ-rel
nix run .#negative-templ-rel
nix run .#schema-templ-rel
nix run ./verify# -- experiment run askcos verify/experiments/templ_rel_matches.py
```

The full account is "What the comparison found" in the
[README](../../README.md#what-the-comparison-found) and the comparison section
of [FERMENT.md](../../FERMENT.md).
