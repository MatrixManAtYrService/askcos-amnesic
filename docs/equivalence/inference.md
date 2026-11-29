# Inference: ONNX conversion and ONNX Runtime Web

**Headline: 6.3e-5 on a logit from the conversion, and a further 5.7e-6 from
running it in a browser.** Both are float rounding. Neither changes which
templates are proposed; together they can move one template across the
cumulative-probability cut, which is counted wherever it happens.

## What replaces what

| Upstream | In the tab |
|---|---|
| PyTorch 1.12.1 under TorchServe | the same weights converted to ONNX (opset 13) at build time, run by ONNX Runtime Web on its CPU-WASM backend |

**Converted and external.** The weights are never hand-ported, and the
runtime is an existing project. This page covers the template relevance
network only, for the `bkms_metabolic` set. `fast_filter` (TensorFlow, via
`tf2onnx`) is not converted yet and will add its own row.

## The claims and the bounds

There are two steps between upstream's network and the tab's, and each is
measured separately so that a difference can be attributed.

| Step | Compared | Worst difference | Enforced |
|---|---|---|---|
| Conversion | the ONNX graph against PyTorch, same inputs | 6.3e-5 on a logit | the weights derivation refuses to install if the graph disagrees with PyTorch |
| Runtime | ONNX Runtime Web in a tab against onnxruntime-python, same graph | 5.7e-6 over 7,984 logits | reported by `diff-digest`, not failed |

**Why the bound is this size.** Both are f32 arithmetic performed in a
different order: an exporter that fuses and reorders operations, and a WASM
kernel that sums in a different order from a native one. Neither side is the
"true" value. Upstream's own scores differ between x86_64 and arm64 by up to
7e-7 for the same reason.

## What that does to an answer

Logits become a ranking and then a cut at cumulative probability 0.999.

- **The ranking is unaffected** on all 76 molecules, apart from one
  template's rank number moving by one position for one molecule in the
  browser run, with no change to the answer.
- **The cut can move by one template.** For one molecule upstream's sum
  reaches 0.999 one position later than the candidate's, by a margin of
  5.3e-8. That template is set aside and counted; see
  [retro_template_relevance.md](retro_template_relevance.md).

A user comparing the tab with upstream should therefore expect scores to
agree to about four decimal places, and may see the least likely template of
a long list present on one side and absent on the other.

## What is not covered

- WebGPU. Only the CPU-WASM backend has run.
- Template sets other than `bkms_metabolic`. Each is a separate conversion
  with its own measured difference.
- Quantised or pruned graphs, which would trade this bound for download size
  and have not been tried.
- The browser comparison was driven by hand in Chrome and on the fermenter's
  headless Chromium; it is not a flake check.

## Re-run it

```
nix build .#template-relevance-bkms                      # conversion, checked against PyTorch
nix run .#browser-page                                   # the tab posts its digest
nix run .#digest-templ-rel -- <logits.json> node.json    # the same run under node
nix run .#diff-digest -- browser-digest.json node.json
```

Background: phase 2c in [PLAN.md](../../PLAN.md).
