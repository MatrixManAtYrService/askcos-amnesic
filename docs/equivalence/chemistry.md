# Chemistry: RDKit and `rdchiral_cpp`

**Headline: identical, for what has been compared.** Fingerprints, canonical
SMILES and template application agree with upstream exactly on everything
compared. There is no epsilon here, because nothing in this layer is
approximate. The three molecular descriptors added for `expand_one` are the
exception, and the only one: they are built and pinned by tests, and nothing
has yet compared them against upstream's own RDKit.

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
4. The three descriptors `expand_one` reads off a molecule — the root mean
   square molecular weight, the ring count, and the heavy atoms, non-aromatic
   ring bonds and assigned chiral centres the relevance heuristic uses — are
   the numbers upstream's RDKit produces. **Claimed here, not yet measured
   against upstream**: see below.

## The descriptors `expand_one` reads

Added 2026-12-01, and the honest status is that they are *built and pinned*
rather than compared. `expand_one`'s controller reaches into RDKit in two
places that are not template application, and both now exist on the module's
surface:

| On the surface | Upstream | Notes |
|---|---|---|
| `rmsMolwt(smiles)` | `descriptors_util.rms_molecular_weight` | `sqrt(mean(ExactMolWt(f)**2))` over `.`-separated fragments |
| `numRings(smiles)` | `descriptors_util.number_of_rings` | `GetRingInfo().NumRings()`, the SSSR count sanitisation leaves |
| `shape(smiles)` | `expand_one_controller._get_relevance` | `{heavyAtoms, nonaromaticRingBonds, chiralCenters}` |

Three upstream behaviours are mirrored on purpose, because each changes an
answer rather than guarding one:

- **`molecular_weight` has a fallback parse.** The Python takes the weight,
  catches *any* exception, and parses again with `sanitize=False` plus
  `UpdatePropertyCache(strict=False)`. So a molecule RDKit refuses to sanitise
  still gets a weight, and only a SMILES that will not parse at all comes back
  empty. A guard that returned nothing for the unsanitisable case would
  disagree with upstream about real molecules.
- **`nonaromaticRingBonds` is not a ring-bond count.** Upstream sums
  `b.IsInRing() - b.GetIsAromatic()`, a difference of booleans, so an aromatic
  ring bond contributes zero and **benzene scores zero**. It is also signed:
  an aromatic bond outside a ring would contribute `-1`, and upstream's
  `np.power(-1, 1.5)` is nan. The arithmetic is mirrored so that nan stays
  reachable instead of being quietly floored.
- **`chiralCenters` counts assigned centres only**, which is what
  `FindMolChiralCenters` reports at its defaults: assign stereochemistry with
  `force=True` and no possible-centre flagging, then count the atoms carrying
  a `_CIPCode`. `C[C@H](N)C(=O)O` counts 1 and `CC(N)C(=O)O` counts 0.

**Where upstream raises, these return null.** All three of upstream's call
sites pass `Chem.MolFromSmiles(...)` on without checking for `None`, so an
unreadable fragment is an `AttributeError` out of a worker. Null reports the
same fact without deciding what the caller does about it; what the port does
is recorded in [expand_one.md](expand_one.md) as a deliberate divergence.

The empty SMILES is **not** that case, and is worth saying out loud because it
is also how upstream's catalogue comes to sell the empty molecule for $15:
`MolFromSmiles("")` is an empty molecule rather than `None`, so it weighs
`0.0`, has no rings, and has a shape of all zeroes. `rmsMolwt("")` is `0.0`
here too.

Pinned by `nix/chem/test.mjs`, which runs in the build, and **identically at
both RDKit pins**: 2020.09.5 and 2021.03.5 give the same answers for every
case above, chirality defaults included. What is still missing is the
comparison against upstream's own values, which needs the recorder described
in [expand_one.md](expand_one.md) — until that runs, claim 4 above says these
are the right rules, not that upstream agreed.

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

- **The three descriptors above, against upstream.** They are pinned by this
  repository's own tests and by nothing of upstream's. The comparison is a
  stage of `expand_one_matches`, which does not exist yet.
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
