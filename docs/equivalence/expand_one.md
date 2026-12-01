# `expand_one`: one retrosynthetic step

**Headline: nothing is measured yet. The port exists, 35 of its own tests
pass, and it has never been run against upstream.**

That comes first because the rest of this page is detailed enough to read
like a result. It is not one. What is here is the port, the seam the
comparison will use, and — the reason to write the page before the
measurement — the places where the port is **deliberately not** upstream.
Those decisions were made while reading upstream's Python, and a decision
that is not written down at the time becomes a bug somebody finds later and
mistakes for an accident.

## What replaces what

| Upstream | In the tab |
|---|---|
| `expand_one_controller.py` at pin `9cb7a67`, 686 lines of orchestration over six HTTP services | `modules/expand_one`, a Rust crate compiled to WASM (240 KB) |

**Ported**, and it is the one component where "ported" means almost nothing
about arithmetic. `expand_one` canonicalises, deduplicates, checks ban lists,
filters, prices, scores, reranks and numbers. The models it calls are each
their own component with their own page. What this crate is, is the sequence
and the bookkeeping — and the bookkeeping is where a difference stops being a
tolerance and starts being a different tree.

## The reference path, exactly

Not the service's own defaults. `mcts/api/expand_one_api.py` builds the
request, and it differs from `expand_one_server.py`'s `RequestBody` defaults
in ways that decide which of the controller's blocks run at all:

| Field | What MCTS sends | What the service would default to |
|---|---|---|
| `return_reacting_atoms` | `False`, hardcoded with a comment saying tree search always disables it | `True` |
| `cluster_precursors` | `False` (`ExpandOneOptions`) | `True` |
| `extract_template` | `False` | `False` |
| `selectivity_check` | `False` | `False` |
| `retro_rerank_backend` | `None`, and then **stripped from the request** | `"relevance_heuristic"` |

That last one is worth its own sentence. `ExpandOneAPI` ends with
`input = {k: v for k, v in input.items() if v is not None}`, so a `None`
never reaches FastAPI — the comment says sending null "seems to fail the
validation check and break the defaulting mechanism". The effect is that
MCTS's `None` lands on the wrapper's `"relevance_heuristic"`, which is why
that is the rerank this crate defaults to and the only one on the search
path.

So four of the controller's blocks never run when a tree search is the
caller: template extraction, reacting atoms, the selectivity check and
clustering. `Options` **refuses** them rather than ignoring them — a port
that quietly answered a different question is how a comparison confirms
nothing.

### Two upstream fragilities on this path, neither of them ours to fix

- **A response that does not fit the model is a dead end.**
  `ExpandOneAPI.__call__` validates with `ExpandOneResponse(**response)` and
  catches `ValidationError` by returning `None`. MCTS then has no precursors
  for that chemical, which is indistinguishable from a molecule nothing can
  make. A malformed answer and an unmakeable molecule are the same event.
- **`rms_molecular_weight` raises on a fragment RDKit cannot read.**
  `molecular_weight` returns `None` for one, and `np.square` of a list
  containing `None` is an object array that numpy refuses. So an unreadable
  precursor does not score badly, it ends the expansion — and the exception
  propagates to the service, whose `/get_outcomes` catches it and returns
  `status: FAIL`, which `ExpandOneAPI` turns into `None`, which MCTS reads as
  a chemical with no precursors. Three layers, one dead end.
- **`molecular_weight` has a second chance and `number_of_rings` has none.**
  The first falls back to `MolFromSmiles(smiles, sanitize=False)` plus
  `UpdatePropertyCache(strict=False)`, so it answers for molecules a strict
  parse rejects; the second calls `mol.GetRingInfo()` straight and raises on
  `None`. The port's chemistry has to be wrong in the same two ways in the
  same two places.
- **`max_num_for_clustering: int = 100,`** in `expand_one_server.py` — the
  trailing comma makes the declared default a tuple. It is unreachable from
  the search path, because clustering is off, and it is the kind of thing
  worth having written down before somebody turns clustering on.

## The deliberate divergences

Three. Each is a case where upstream does something that would turn a broken
service into a plausible-looking answer, and where mirroring it exactly would
defeat the purpose of having a comparison at all. All three are flagged in
the source at the point they happen.

### 1. A filter that answers short is refused, not truncated

Upstream does `zip(results, plausibilities)`. If the `fast_filter` batch call
returns fewer scores than it was asked about, `zip` stops at the shorter one
and the tail of the precursors is dropped **as though it had been judged
implausible**. The port returns `Error::Mismatched { callee: "fast_filter" }`
instead.

The reasoning: a narrower tree that looks plausible is the single outcome
this whole verification effort exists to prevent. There is no observable
difference between "upstream considered these precursors and rejected them"
and "upstream never heard about them", and a search is a thing people make
decisions from.

An **empty** answer is different and is mirrored exactly: upstream
substitutes `0.5` for every reaction, which is below the default threshold of
`0.75`, so every precursor is dropped and the node looks like a dead end.
That is reproduced, and then recorded — `Expansion::died_of_a_filter_outage`
— because upstream has no way to report it and no way to notice it. A search
run during a filter outage returns a tree whose every leaf is spurious and
says nothing about it.

### 2. A zero model score is `-inf`, not an exception

`_get_relevance` divides by `average_model_score` with no guard. On a zero
score Python raises `ZeroDivisionError`; Rust gives negative infinity. Since
every other term is negative and the sort is descending, `-inf` means "worst
precursor", which is the direction the arithmetic was already heading.

`relevance_score` returns `None` for that case rather than picking either
behaviour, so the decision belongs to the caller; `rerank` makes it `-inf`.
Upstream's scores come out of a softmax and so are never exactly zero, which
makes this unreachable rather than merely unlikely — but "unreachable" is a
claim about the model and this crate does not get to assume it.

### 3. An unreadable fragment gets a zero shape, not a panic

The relevance heuristic reads `mol.GetNumHeavyAtoms()` on a fragment the
pricer could not price. If RDKit could not parse that fragment, upstream
raises on `None`. The port scores it as a fragment of zero heavy atoms, zero
non-aromatic ring bonds and zero chiral centres.

The alternative is a panic inside a tree search, in WASM, in a tab. A
fragment that RDKit cannot read also cannot have been produced by RDKit's own
canonicalisation one step earlier, so reaching this needs a chemistry module
that disagrees with itself — and if that happens, a wrong precursor score is
a better failure than a dead page.

## Upstream behaviours the port encodes rather than corrects

These are not divergences. They are places where upstream's code does
something surprising and the port does the same surprising thing on purpose,
each pinned by a test:

| Behaviour | Why it is surprising |
|---|---|
| `average_model_score` is a **sum** | The divisor is the number of backends *asked*, not the number of results that contributed, and duplicates accumulate into the same field. With one backend — the search's default — an outcome two templates both reach scores higher than either alone, which then divides the relevance heuristic and moves the rank |
| Retro rank ties **share** a rank | `current_rank` advances only when `normalized_model_score` changes, compared with `!=` on the float, so `[0.5, 0.5, 0.2]` ranks `[1, 1, 3]` |
| `precursor_rank` depends on **insertion order** | `sorted(..., reverse=True)` is stable, so equal `precursor_score` keeps dedup order, which keeps retro arrival order. A port that sorted unstably would match every score and disagree about every tied rank |
| The filter is asked about the **raw** product | `processed_product = smiles`, the controller's unmodified argument, while the precursor side is canonical — so the reaction handed to the filter is `canonical_precursors>>raw_product`. Kept deliberately rather than by coincidence |
| `banned_reactions` is checked against **two spellings** | One using the raw input SMILES and one the canonical form; either match drops it |
| A negative price is purchasable | `is_terminal` reads `bool(ppg)`, not `ppg > 0`. The port read `> 0.0` until the catalogue was converted and no row turned out to be priced at or below zero — see [the pricer's page](pricer.md). It now reads `!= 0.0`, which is also what `relevance.rs` always read |
| The `necessary_reagent` term is dead | `result["template"]` is only set by the template-extraction block, and the lookup sits inside a bare `except (KeyError, TypeError)` that yields `""`. So `-4 * atoms²` contributes nothing to any tree search. Implemented because the flags are reachable from the UI, and because a term that is dead by accident is worth being dead on purpose |
| Pricing happens **after** the threshold, cached per call | So an implausible precursor is never priced, and two outcomes sharing a fragment price it once. Reordering it would change how many times a callee is asked, which is itself compared |
| A buyable fragment is never measured | The shape numbers are read *inside* `_get_relevance`, after the `if ppg:` branch has already returned. Computing them eagerly would agree on every value and ask the chemistry module a different number of times |

## How the comparison will work

`modules/expand_one/src/recorded.rs`, built and tested, not yet driven:

upstream runs the expansion; what each of its six callees answered is
**recorded**; the port replays exactly those answers. A difference is then
the orchestration, with nowhere else to hide.

The alternative — letting the port call the models itself — would leave every
difference free to be a model answering twice within its own tolerance. The
retro model's claim is "scores within 1e-4", not "identical", and a
difference of 1e-4 in a model score is enough to reorder two precursors with
adjacent scores and so to renumber every rank below them. This is the same
seam, in the same place and for the same reason, that
`verify/experiments/tree_search_matches.py` uses on the search above this
one.

**A missing answer is a hole in the input, never a service that said
nothing.** `Callees` returns values rather than `Result`s, because upstream's
own clients swallow their failures — the pricer answers `0.0` for a
connection error exactly as for a catalogue miss. That leaves a recording
that is *short* looking like a service that answered neutrally, and the port
would then answer a different question while the comparison reported
agreement about it. So misses are collected and `answer` refuses the request,
naming what was asked for. These, by contrast, are real answers and are
replayed as such:

| In the recording | What it means |
|---|---|
| `canonical["x"] = null` | RDKit could not read it; upstream drops the precursor |
| `retro[option] = null` | the backend was down; upstream skips it with a message and narrows the answer rather than ending it |
| `filter_answered: []` | the batch call came back empty, which is what triggers the `0.5` substitution |

The runner is `nix run .#expand-one-run -- requests.jsonl answers.jsonl`:
one JSON request per line, one answer per line, no chemistry module and no
weights, because everything the port would have asked for is in the request.

### What has to exist before the recording can be made

Reading `expand_one_controller.py` for the call sites turned up a split that
decides how much work the comparison is. Four of the six callees are HTTP,
all through the gateway, and recording them is a matter of asking the same
thing:

| Callee | Route |
|---|---|
| retro | `POST /api/retro/call-sync` |
| fast_filter, batched | `POST /api/fast-filter/batch/call-sync` |
| scscore, batched | `POST /api/scscore/batch/call-sync` |
| pricer | `POST /api/pricer/lookup-smiles` — already driven, see [the pricer's page](pricer.md) |

The other two are **not services**. `canonicalize_smiles`,
`rms_molecular_weight`, `number_of_rings` and the three shape numbers are
RDKit calls the controller makes in its own process (`descriptors_util.py`).
Two consequences, and they are the next pieces of work rather than
difficulties:

1. **The chemistry module now exposes them** — done 2026-12-01, and it was the
   smaller half. `rmsMolwt`, `numRings` and `shape` are on the surface in
   `nix/chem/chem.cpp`, mirroring `molecular_weight`'s fallback parse, the
   signed boolean subtraction that makes benzene score zero for ring bonds,
   and `FindMolChiralCenters`' assigned-centres-only default. Pinned by
   `nix/chem/test.mjs` at both RDKit pins, written up in
   [chemistry.md](chemistry.md), and **not yet compared against upstream**:
   that comparison is part of this page's experiment, not of chemistry's.

   One decision worth recording: the surface mirrors upstream's *function*
   boundary (`rms_molecular_weight`), not RDKit's (`ExactMolWt`). So the
   fragment split and the root-mean-square live in C++ beside the chemistry,
   which keeps `Callees` as it was and keeps one seam rather than two. The
   cost is that the arithmetic is not natively testable in the crate; it is
   four lines, and the alternative was changing the recording's shape for
   them.
2. **Recording upstream's own answers for them needs upstream's own
   process**, not a gateway call. The alternative is to record what *our*
   chemistry module says, which would make a difference here either
   orchestration or chemistry — and chemistry is a verified component, so
   that is a defensible scope rather than a hole. It is a weaker claim and
   the page will say which one was made.

### What the recorder has to patch, read off the controller

Written down now, while the source is open, because every line of it is a
place to get the seam wrong. `GATEWAY_URL` has to be set first: the module
builds its clients at import time from it, defaulting to
`http://0.0.0.0:9100`.

| What upstream calls | Where the name lives | Patch |
|---|---|---|
| retro | module global `retro_controller`, bound to `self.retro_controller` in `__init__` | the module attribute, before the controller is constructed |
| fast_filter, batched | module global `fast_filter_batch`, likewise bound | the module attribute |
| scscore, batched | module global `scscorer_batch`, likewise bound | the module attribute |
| pricer | module globals `pricer` and `pricer_smarts`, used **directly** by the module-level `_price_fragment`, not through `self` | the module attributes, which covers both users since the name resolves at call time |
| canonicalize | module function `canonicalize_smiles`; the dedup step also calls `Chem.MolToSmiles(mol, isomericSmiles=True)` inline on the target | the module function, and the inline call recorded by canonicalising the target the same way |
| rms_molwt, num_rings | imported **into** the controller's namespace from `descriptors_util` | the controller module's attributes, not `descriptors_util`'s |

**The shape numbers cannot be patched at all, and that is the one real
wrinkle.** `_get_relevance` runs in a `multiprocessing.Pool` created in
`__init__`, so the heavy-atom, ring-bond and chiral-centre reads happen in a
child process and nothing a patch collects there comes back. They are pure
functions of the fragment in a given RDKit, so the recorder computes them in
its own process for every fragment it saw priced — with upstream's own RDKit,
which is the thing being recorded. That is a weaker recording than the other
six and the page will say so: it records what upstream's RDKit answers for
that string, not that upstream's child process asked about that string.

## What is not covered

Everything, so far. Specifically:

- **The comparison itself.** No experiment exists; `verify/experiments/`
  has no `expand_one_matches.py`. Until it does, no number from this
  component belongs in the README table and its row stays ☐.
- **`attribute_filter`**, `threshold` and `top_k` on `RetroBackendOption`.
  MCTS defaults the first to `[]` and the other two are retrosim's; the crate
  does not model any of them, so the recording key does not distinguish two
  options that differ only there.
- **The four blocks off the search path**: clustering, template extraction,
  reacting atoms, the selectivity check. `Options` refuses them.
- **Input carrying atom maps.** Upstream canonicalises the product **twice
  under one name**: `canonicalize_smiles`, which clears atom-map numbers, and
  then `Chem.MolToSmiles(mol, isomericSmiles=True)`, which does not — and it
  is the *second* that decides the self-reaction test and one of the two
  banned-reaction spellings. The port models a single form, so for a mapped
  input it compares the wrong spelling in two places. MCTS canonicalises its
  target with the second form, which keeps maps, so this is reachable from a
  user's own request rather than unreachable.

  It is written here rather than fixed because fixing it changes the
  recording's shape — a second canonical answer per product — and the
  comparison's first measurement is worth more than its completeness. Until
  then it is **excluded by construction, not by luck**:
  `nix/golden/record_expand_one.py` computes both forms before it expands
  anything, skips the molecule when they differ, and the run reports which
  ones it skipped. PLAN phase 5's item 11 is the same note from the other
  side.
- **`reaxys`**, upstream's default retro model and not the one this
  repository has verified. The verified set is `bkms_metabolic`; see PLAN's
  near-term target for why that is a licensing question as much as a
  verification one.
