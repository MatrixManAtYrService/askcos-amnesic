# `atom_map_rxnmapper`, the atom mapper, and one step's reacting atoms

**Headline: over 287 reactions that upstream's own mapper answers, the port
asks the network the same question, reaches the same mapping, writes the
same mapped reaction and names the same reacting atoms in every one; the
confidence is within 2.7e-6. One reaction's renumbered reactants are
written in another order, atom for atom the same.** The reference is a
recording made by upstream's own interpreters on a laptop, not the running
service: see "Two levels of evidence" at the end. It has not been to the
fermenter.

This is what upstream's frontend asks of every one-step expansion
(`return_reacting_atoms: true`, its default): each precursor atom-mapped
against the target, and the target's atoms that change highlighted. Before
this the build answered that request `422 not in this build: the
request.return_reacting_atoms`, and its frontend was started with the
option off. It was line 3 of [guest.md](guest.md), and stood by decision
until 2026-12-12.

It is the third module ported under PLAN.md's phase 8 rule, and the first
whose network is converted and not ported.

## What replaces what

| Upstream | In the tab |
|---|---|
| `atom_map/rxnmapper`: forty lines over `rxnmapper==0.3.0` from PyPI, `RXNMapper().get_attention_guided_atom_maps(batch)` | `web/runtime/mapper.mjs`, in a worker of its own (`mapper_worker.mjs`) |
| rxn-chem-utils' `canonicalize_smiles` through `process_reaction`: atom maps removed, each compound canonicalised, each side sorted | `nix/chem/mapper.cpp`, `prepare`: a WASM module of its own with an RDKit of its own |
| `SmilesTokenizer`: `[CLS]`, one regular expression's matches, `[SEP]`, a 591-line vocabulary | `modules/atom_map_rxnmapper` (Rust, WASM), `tokenize` and `encode` |
| `transformers.AlbertModel`, 12 layers sharing one set of weights, of which layer 10's head 5 is read | an ONNX graph of 2.9 MB under ONNX Runtime Web: ten layers and the eleventh's queries and keys for that head (`nix/weights/convert_rxnmapper.py`) |
| `AttentionScorer`: product atoms given reactant atoms one at a time, most confident first; each choice multiplies its neighbours' attention by 90 | the same crate, `Mapper::map` |
| `generate_atom_mapped_reaction_atoms`: the reaction written again with the mapping in it | `mapper.cpp`, `write` |
| `expand_one_controller.py`, "reacting atoms computation", and `rdchiral_util.get_reacting_atoms` | `mapper.cpp`, `outputOrder` and `reacting`; `mapper.mjs`, `reactingAtoms` |
| the gateway's `atom_map/controller.py` and `atom_map/rxnmapper.py`, and Celery for `call-async` | `mapper.mjs`: the same request shapes and responses, and the page's own task queue |
| the model, inside the wheel (MIT, the wheel's LICENSE) | `model.onnx` and `meta.json`, 2.9 MB, a dataset of kind `module` |

**Converted, with the network written out.** Upstream runs whatever
`transformers` pip resolves for Python 3.8 (4.46.3 on 2026-12-12; the
module's Dockerfile does not pin it, nor rxn-chem-utils). nixpkgs carries
transformers 5. So the conversion does not import it: the model is small
enough to state, and `convert_rxnmapper.py` is that arithmetic over the
checkpoint's own tensors by name, exported, and held to PyTorch before it
installs. It stops where RXNMapper stops reading, so the graph has no
output nobody uses.

## What upstream does that a reader would not guess

Each is reproduced.

- **The tokenizer would lower-case every reaction, and does not by
  accident.** `BertTokenizer.do_lower_case` defaults to true, and
  `transformers`' `tokenize` lower-cases when `hasattr(self,
  "do_lower_case")` and it is true. In 4.46.3 that attribute is a property
  reading `self.basic_tokenizer.do_lower_case`; `SmilesTokenizer` replaces
  the basic tokenizer with one that has no such attribute, so the property
  raises, `hasattr` is false, and `CCO` stays `CCO`. Read in upstream's own
  environment, and confirmed by the recording's token ids.
- **A character the pattern does not match is dropped** from what the
  network sees (`findall`), and a token outside the vocabulary is `[UNK]`.
- **`expand_one` reads the mapper's numbering with another RDKit's order.**
  The mapper numbers the product's atoms 1, 2, 3 in the order RDKit
  2020.09.5 writes its canonical SMILES. `expand_one` turns those numbers
  back into the target's own atoms with `_smilesAtomOutputOrder` from RDKit
  2022.09.5. Where the two releases order a molecule's atoms alike, which
  is every target of this corpus, that is right. Here both are one RDKit,
  so it is right by construction; see "What is not covered".
- **The product's side of `mapped_smiles` is written once an expansion**,
  from the first precursor that mapped, and used for the rest.
- **A reaction that cannot be mapped is `None`, alone.** The service maps
  256 at once and, when anything raises, each by itself. A compound RDKit
  will not sanitise does not raise where one would expect: the reaction
  becomes empty, and the exception comes later, from asking RDKit about the
  nothing either side of its arrow.
- **The controller fails on a failure.** When every reaction is `None` the
  wrapper answers a 500 with no list, and the controller iterates the list
  it does not have: an uncaught exception.

## The claim, in the order it is judged

For each reaction, stage by stage, so that a difference has an address:

1. **`reaction`**: the string the transformer is asked. Identical.
2. **`ids`**: the tokenizer's `input_ids`. Identical.
3. **`vector`**: for each product atom, the reactant atom it is given.
   Identical.
4. **`mapped_rxn`**: what the service answers. Identical, as a string.
5. **`confidence`**, and each atom's: within a bound.
6. **`reacting_atoms`**: what `expand_one` says changed. Identical.
7. **`mapped_smiles`**: both sides renumbered into the target's atoms.
   Identical as a string, or the same mapped molecules written in another
   order, counted apart.

## The bound, and why it is that size

| | measured | enforced |
|---|---|---|
| stages 1 to 4 and 6 | no difference, 287 of 287 | none allowed |
| a product atom's confidence | 2.7e-6 | 1e-3 |
| a reaction's confidence | 2.6e-6 | not enforced |
| `mapped_smiles` respelled | 1 of 287 | at most 1 |
| the graph under ONNX Runtime against PyTorch, a probability | 9.3e-6 | 2e-5 |
| a reaction in a padded batch against alone | 1.1e-5 | 2e-5 |

The confidence is a ratio of float32 attentions, and the port's come from
ONNX Runtime Web where upstream's come from PyTorch 1.12: the conversion's
own rounding is what remains. It cannot be exact, and nothing downstream
reads it but the wrapper's own route.

The mapping can be exact and is, though it is chosen by `argmax` over those
same floats. Each choice's room is recorded (`margin`: the chosen entry
less the largest smaller one). 50 of 287 reactions made some choice with
less than 1e-5 to spare, the least 1.1e-7, which is inside the rounding;
all 287 map the same. The room is measured against every other entry,
another product atom's row included, and taking two product atoms in the
other order need not change what either is given; how many of the 50 are
that kind was not counted. So a different mapping from upstream's is
possible on a reaction not in this corpus, and would be between entries
that close.

## Over what

`corpus/fast_filter.txt`: 287 reactions in 74 expansions, each a precursor
upstream's own retro model proposed for one of 74 targets, written as
`expand_one` writes a reaction to the mapper. 6 to 199 tokens, median 70.
210 of them have reacting atoms.

The recording (`golden/atom_map_rxnmapper.json`) was made on an arm64
laptop, 2026-12-12, by upstream's own interpreters:

| half | environment | versions |
|---|---|---|
| the mapper (`nix/golden/record_atom_map.py`) | `atom_map/rxnmapper`'s | Python 3.8.17, rxnmapper 0.3.0, transformers 4.46.3, PyTorch 1.12.1, rxn-chem-utils 1.6.0, RDKit 2021.03.5 |
| `expand_one` (`nix/golden/record_atom_map_expand.py`) | `tree_search/expand_one`'s | RDKit 2022.09.5 |

RDKit 2021.03.5 stands in for upstream's 2020.09.5 on this platform, as it
does for every model service here. The port was run at both: the page's
build (2021.03.5) and `atom-map-rxnmapper-run-pinned` (2020.09.5) give the
same figures above.

Upstream's service asks 256 reactions at once; the recording holds both
that and each alone, and they are the same string in 287 of 287.

## What was set aside

- **One `mapped_smiles` written in another order.** A glycosyl ester's
  renumbered reactants: `expand_one` writes them with RDKit 2022.09.5 and
  this build with the mapper's release, and the two canonical orders
  differ for that molecule. Read and written again by one RDKit the two
  are one string, so the same atoms carry the same numbers. Its reacting
  atoms are the same.

Nothing else.

## Why the check can fail

- The neighbour multiplier set to 1 where it is 90, everything else as
  built: 97 of 287 mappings differ, 96 mapped reactions, 55 lists of
  reacting atoms, and none of the 96 differing `mapped_smiles` is counted
  as respelled.
- The respelling allowance was first written as "the same compounds
  carrying the same set of numbers". Against that broken build it accepted
  67 different mappings as respellings. It is now what it says above, and
  accepts none.
- `modules/atom_map_rxnmapper`'s tests hold the tokenizer to Python's own
  `re.findall` over 48 reactions, numpy's summation to cases where summing
  left to right gives another answer, and the mapping to cases worked by
  hand, the multiplier's among them.
- `nix/chem/mapper_test.mjs` holds the chemistry to the example in
  upstream's own comment (`C1=CC=C2C=C(C=CC2=C1)OCC`, output order
  `[12,11,10,5,6,7,8,9,0,1,2,3,4]`) and to an esterification worked by
  hand.
- `nix/live/gateway_check.mjs`: one step of ethyl acetate with reacting
  atoms names atoms 3 and 4 of `CCOC(C)=O` for acetic acid and ethanol,
  the ester oxygen and the carbonyl carbon; not chosen, the mapper is
  refused at the door by name and is not loaded.

## What is not covered

- **The running service, on x86, at upstream's pins.** The steps are
  written (`verify/askcos_verify/routes.py`: "one step, with reacting
  atoms" and nine of the mapper's own routes) and have not been run.
- **A target whose atoms RDKit 2020.09.5 and 2022.09.5 order
  differently.** There upstream highlights other atoms than the mapper
  meant, and this build does not. No target here is one: the renumbered
  product is the same string in 287 of 287, and the one molecule the
  releases order differently is a reactant. A comparison on the fermenter
  over more targets is what would find one.
- **A reaction past 512 tokens**, which upstream's model raises on and
  answers `None`; the port refuses it at the same count, and the corpus's
  longest is 199.
- **Fragment bonds (`~`) and extended reaction SMILES**, which
  rxn-chem-utils reads and upstream maps. `expand_one` writes neither.
  Asked through the mapper's own route, they are refused by name, 501.
- **The other two atom mappers**, `indigo` and `wln`: refused by name.
- **`extract_template`, `selectivity_check`, `cluster_precursors`**: the
  other three blocks of `expand_one` a search never reaches. Still
  refused.
- **A search.** Upstream's planners send `return_reacting_atoms: false`
  whatever was asked, and so does this build.

## What it costs

| | |
|---|---|
| download | 2.9 MB: `model.onnx` 2,890,671 bytes and `meta.json` |
| memory, the worker's two WASM memories | 68 MB: 64 MB is Emscripten's initial memory for its RDKit, not outgrown; 1.2 MB the tokenizer and mapping |
| a reaction, under node on a laptop | median 20 ms, most 60 ms, loading 0.2 s |
| one step's 175 precursors, at that rate | about 4 s after the expansion itself |

ONNX Runtime's own memory is not in the second row. The network is asked
sixteen reactions at a time, sorted by length, on one thread.

Its answers are not kept in a session: an expansion's recording is the
search's, which never asks for atoms, and the mapping is made again when a
result is shown again. So a saved one step shown in a browser without the
mapper is refused as a live one would be.

## In a browser

One run, 2026-12-12, on a laptop: the runtime page (`runtime.html`, the
page's own tab runtime with no first screen) in headless Chromium 155
(Brave's), driven by `nix/browser/mapper_check.js`. One step of ethyl
acetate, `bkms_metabolic`, asked as a task and polled.

| | |
|---|---|
| asked before the module was allowed | 422: "the module atom_map_rxnmapper was not chosen for this session (a 3 MB download; its terms: MIT ...); allow it in the amnesic view before asking it anything"; nothing loaded |
| allowed, and asked | 32 precursors, every one mapped, 28 with reacting atoms; 2.6 s with the expansion live and the worker starting (0.23 s, the graph from the host) |
| asked again | the same answer; 0.61 s, the expansion from its recording, so about 17 ms a reaction |
| asked with `return_reacting_atoms: false` | 32 precursors, none mapped; 0.05 s |
| `POST /api/atom-map/controller/call-sync` | the mapped esterification, the string node's gateway check gets |
| the worker ended, and asked again | the same answer; 0.87 s, the worker started again |
| the worker's two WASM memories | 1,179,648 and 67,108,864 bytes, as under node |

The four precursors without reacting atoms are ones with a product atom no
reactant atom was given, ethanol alone among them: upstream's
`get_reacting_atoms` answers nothing for those, by its own comment "to be
conservative".

**Not run: the hosted site**, where the module is a tick on the first
screen and the frontend draws the highlight. `nix/frontend/drive_hosted.js`
has a step for it ("reacting atoms"), and `browser-hosted` on this laptop
that day failed at the first screen in every visit, before any step
("Cache.put() encountered a network error", the service worker not
started), and failed the same way from the commit before this work. So
that is not this change, and it is also not a result. The disk was 98%
full; whether that is the cause was not established.

## How to re-run it

```
nix build .#checks.aarch64-darwin.atom-map-rxnmapper-smoke   # the port against the recording
nix run .#atom-map-rxnmapper-run -- corpus/fast_filter.txt answers.json golden/atom_map_rxnmapper.json
nix run .#atom-map-rxnmapper-run-pinned -- ...                # the same, at RDKit 2020.09.5

# in a browser, against the built runtime page (`nix build .#browser-page`):
node nix/browser/headless.mjs <chromium> <page> out.json 8690 --path /runtime.html \
  --ready __runtimeReady --call __mapperCheck --inject nix/browser/mapper_check.js

# the recording, which needs the upstream environments resolved:
nix run .#upstream-python-rxnmapper -- $PWD/nix/golden/record_atom_map.py $PWD/corpus/fast_filter.txt $PWD/golden/atom_map_rxnmapper.json
nix run .#upstream-python-expand_one -- $PWD/nix/golden/record_atom_map_expand.py $PWD/golden/atom_map_rxnmapper.json
```

## Two levels of evidence

This page has the first: **a recording of upstream's own code**, made by
the module's interpreter on a laptop, with one RDKit substituted. It does
not have the second, the running service at upstream's pins on x86, so the
README's row is ◑ and not ✅.
