# Chemistry: RDKit and `rdchiral_cpp`

**Headline: identical.** Fingerprints, canonical SMILES and template
application agree with upstream exactly on everything compared. There is no
epsilon here, because nothing in this layer is approximate.

## What replaces what

| Upstream | In the tab |
|---|---|
| RDKit 2020.09.5, from conda-forge | the same RDKit release, compiled with Emscripten |
| `rdchiral_cpp` 1.1.2, from conda-forge | the same C++ source, compiled into the same WASM module |

**Compiled, not rewritten.** No chemistry was reimplemented. The version is a
build variant (`nix/chem`), and the default tracks the version the committed
recording was made with, 2021.03.5, which agrees with 2020.09.5 bit for bit
on the corpus.

## The claims

1. The WASM build applies templates as `rdchiral` does.
2. For the same molecule, the WASM build and upstream's native RDKit produce
   the same canonical SMILES and the same Morgan fingerprint.
3. For the same molecule and template, both produce the same precursors.

## The evidence

- **rdchiral's own 43 test cases** pass under WASM, each run three times to
  catch state leaking between runs. `nix build .#chem`.
- **Fingerprints, 76/76 identical** between the WASM build and upstream's own
  RDKit, recorded from inside upstream's environment. Measured natively on
  arm64 against the recording, and again on x86_64 against upstream's own
  stack at upstream's own pins, through `templ_rel_matches`.
- **Precursors identical for all 76 molecules** in the same comparison, which
  is template application by `rdchiral_cpp` on both sides.

A fingerprint difference is a hard failure of the comparison, not a note: the
same RDKit version, native and under Emscripten, must agree.

## The version is what matters

The same comparison at three RDKit versions under WASM:

| RDKit in WASM | rdchiral's cases | fingerprints differing | precursors rejected |
|---|---|---|---|
| 2020.09.5 (upstream's pin) | 43/43 | 0/76 | 0 |
| 2021.03.5 (the recording's) | 43/43 | 0/76 | 0 |
| 2025.03.6 (nixpkgs) | 43/43 | 4/76 | 20 of about 7,000 |

So Emscripten changes nothing measurable and a newer RDKit does. At 2025.03.6
the chirality-aware fingerprint differs for molecules with isotopes or
several stereocentres, which changes the model's input and therefore its
whole ranking; and it refuses hypervalent phosphorus that the older release
writes. Anyone building this against a newer RDKit should expect both.

## What is not covered

- **76 molecules is a small corpus.** A bulk identity run, tens of thousands
  of SMILES through native and WASM, is planned and not done.
- Only the fingerprint used by template relevance has been compared against
  upstream: 2048 bits, radius 2, with chirality. `scscore` (1024 bits) and
  `fast_filter` (2048 bits, no chirality) use others.
- The template round-trip benchmark (50,016 templates) has not been run.
- Drawing is not built: the WASM module leaves out RDKit's JS drawing
  backends at these versions.

## Re-run it

```
nix build .#chem                 # rdchiral's cases, SMILES, fingerprints
nix run .#compare-templ-rel      # fingerprints and precursors against the recording
nix run ./verify# -- experiment run askcos verify/experiments/templ_rel_matches.py
```

Background: settled decision 2 and phase 2b in [PLAN.md](../../PLAN.md).
