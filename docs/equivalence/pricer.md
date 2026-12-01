# The pricer: is this molecule purchasable?

**Headline: the rules match the service exactly — 250/250 decisions, 200/200
prices at a worst difference of 0. No port is verified by this yet.**

That second sentence is the whole of this page's honesty, so it comes first.
Upstream's pricer has been compared against **a transcription of its own
rules**, not against an implementation in the tab. The tab's pricer will be
DuckDB over Parquet and does not exist. What this page establishes is that the
specification the port will be built from is a true description of the running
system — which is worth establishing before the port, and is not the same
claim as the port being right.

## What replaces what

| Upstream | In the tab |
|---|---|
| `Pricer` / `MongoPricer` (`askcos2_core/utils/pricer.py`) over a Mongo `buyables` collection | **not yet built**: DuckDB over Parquet, planned |

So the "how" is **ported** — the lookup is a few lines of Python with no model
in it, and the port will be ours. The reason it is on the critical path at all
is not difficulty, it is consequence: the pricer is the search's **terminating
condition**. Under the default `termination_logic` of `{"and": ["buyable"]}` a
chemical node is terminal if and only if `bool(ppg)`, so a disagreement here
does not move a score — it changes the *shape* of the tree, and from there the
two searches ask different questions and every later difference is downstream
of this one.

## The claims, in the order they are judged

1. **`buyable`** — for each molecule, purchasable or not. This is what
   `is_terminal` reads, so it is the claim that decides the tree. It is a
   boolean: no tolerance applies to it and none can be argued for.
2. **`catalogue`** — which of the four buyables files the kept row came from.
   Judged only over molecules whose lowest price is **not tied** (see "What
   was set aside").
3. **`prices`** — the number. Judged last and only over molecules both arms
   found, because a `0.0` against a `0.0` is two misses agreeing, which
   `buyable` has already claimed.

The order matters: a difference in 1 makes 2 and 3 undecided rather than
reporting three findings where there is one.

### Which of upstream's own paths is the reference

`MCTSTreeBuilder.create_chemical_node` calls
`POST /api/pricer/lookup-smiles` with `canonicalize=False` and
`source=buyables_source`, once per chemical. That is the path compared.
Upstream has two others, and neither is claimed here:

- `lookup_smiles_list` is a different query — a `$match` with `$in` and a
  `$group` that sorts by `smiles` then `ppg` — and the search does not use it.
- `lookup_smarts` is substructure search. Off the search path **for every
  retro model but one**: `expand_one`'s `_price_fragment` takes it when
  `use_smarts and abs_group_api.has_abs_groups(smiles)`, and `use_smarts` is
  `uses_higher_level`, which is true exactly when a retro model name is in
  `config.HIGHER_LEVEL_MODEL_NAMES` — a set whose one member is
  `uspto_higher_level`. With `reaxys`, `bkms_metabolic` or anything else, the
  exact-match path is the only one. This page's earlier wording said "off the
  search path entirely", which was right about the models that matter here and
  wrong as a statement about the code.

### There are two pricer clients, not one, and they differ

`expand_one` ships its **own** `api/pricer_api.py`, separate from the one in
`mcts`, and the two are not the same client:

| | `mcts`'s | `expand_one`'s |
|---|---|---|
| Returns | `(ppg, source)` | `ppg` alone, typed `-> float` |
| On an empty body or any exception | `0.0, None` | `0.0` |
| What the caller does with `source` | reads it | **discards it**: `_price_fragment` sets `source = ""` on the exact-match branch |

Both read the price from the **raw body** (`response.get("ppg", 0.0)`) after
validating with a `PricerResponse` that pydantic's lax mode will coerce, so
the string-price fragility below is reachable from either.

The consequence for this page: the `prices` and `buyable` claims bind both
callers, while the **`catalogue` claim binds only callers that read `source`**
— which `expand_one` is not. That makes the tie exclusion below less costly
than its 0.9% suggests for the expansion path, and no less necessary for the
search path.

## The bound, and why it is that size

**Zero.** Worst price difference 0.0 over 200 prices, tolerance 1e-9.

The tolerance is not a float-accumulation argument, because there is no
arithmetic here: a price is a decimal currency amount stored as a double and
returned unchanged. 1e-9 is a representation allowance, and the measured
difference is exactly 0 because both arms read the same bytes out of the same
Mongo. A port reading Parquet will have to earn this number again, and may not
reach 0 — Parquet's float64 round-trip is exact, but the conversion from
Mongo's BSON doubles is a place a difference could enter.

## Over what

| | |
|---|---|
| Catalogue | 719,250 rows, `bkms` profile's four buyables files, seed digest `b6c51d734035` |
| Corpus | 250 molecules: 200 sampled from the catalogue, 50 deliberate misses |
| Machine | x86_64, upstream's own stack at upstream's own pins |
| Run | 40 (`pricer_matches.py`, no parameters) |

**The corpus is built, not written, and it has to straddle.** The pricer's
answer space is `{hit, miss}`, so a corpus landing entirely on one side is a
vacuous probe: all misses is indistinguishable from a pricer outage agreeing
with a pricer outage, since upstream returns `0.0` for a refused connection;
all hits never tests the miss that keeps a node non-terminal.
`compare.judge_pricer` refuses both. The 200 hits are every 3,596th row of a
`smiles`-sorted scan — spread rather than clustered, so one vendor's block
cannot supply every case — and the 50 misses are *mangles of those same
strings*, each checked against the catalogue and kept only if really absent. A
near-miss is the interesting miss: it is what a canonicaliser disagreement
looks like from the pricer's side.

## What was set aside

| Set aside | Count | Cause |
|---|---|---|
| Molecules excluded from the `catalogue` claim | 3 | the lowest price is shared by two or more rows |

`MongoPricer.lookup_smiles` is `min(cursor, key=...)` over an **unsorted**
`find`, and `min` keeps the first of the equal minima — so for a tied molecule
the `source` and `properties` are whichever row Mongo's storage layout yielded
first. A claim about those would be a claim about storage layout. The price is
still claimed: the minimum is the minimum whoever sold it.

The exclusion is **read out of the catalogue and stamped onto both arms**, by
`pricer.with_ties`, and that is a correction rather than a design. Run 38
refused it the other way: the lens filtered on a field only the rules arm
could fill, since upstream's service returns one row and never says how many
matched. The two arms' lenses then yielded different sets of keys and the
comparison reported "the same molecule was answered from different catalogues"
about molecules neither arm had disagreed about. `buyable` and `prices` both
confirmed in that run too; the only refutation was the instrument's own
asymmetry. **What a claim covers must be computable before the comparison,
from the inputs, and alike for both arms** — derived from an answer, a claim's
scope becomes a function of the thing being judged.

## Why the check can fail

`comparison_works` runs five assertions about the instrument before the stack
is built, and the run records their verdicts:

| Deliberate breakage | Must be |
|---|---|
| an implementation against itself | confirmed |
| one molecule's buyability flipped | refuted |
| one price moved, decision unchanged | refuted on `prices`, **confirmed** on `buyable` |
| a corpus where nothing was found | refused |
| a corpus where everything was found | refused |

## A reading neither arm can claim: how much of the catalogue is reachable

**199 of 200 sampled rows are stored exactly as upstream's own RDKit spells
them. One is not.**

This is not a comparison, it is a measurement of the data both arms share, and
it is here because nothing else measures it. MCTS looks a molecule up by the
canonical SMILES *its own* RDKit produced — `Chem.MolToSmiles(mol,
isomericSmiles=True)` — and the lookup is an exact string match. So a row
stored in any other spelling is **unreachable for upstream too**: an upstream
fragility to mirror, not to fix, and one the port cannot be blamed for.

Measured by asking the same endpoint with `canonicalize=True`, which makes the
wrapper canonicalise with that exact call and answer for the canonical form.
The one row that did not come back is
`CC(C)(C)c1ccc(OCc2ccc([Mg]Br)cc2)cc1`, a Grignard reagent. **Why** it does
not round-trip is not established here and is not guessed at: an unparseable
row would have been found anyway, because `canonicalize()` returns `""` on
failure and `lookup_smiles` falls back to the raw string with `or smiles`. So
RDKit read it and produced something else, and that something else is in
neither the catalogue nor this measurement.

At 1 in 200 the sample puts the unreachable fraction near 0.5%, which over
719,250 rows would be a few thousand rows no search can reach. That is an
estimate from 200 draws and nothing more; a real number needs the whole
catalogue through upstream's RDKit, which is cheap and has not been done.

## What is not covered

- **The port.** It does not exist. When it lands it plugs into the three
  claims above, which are already written, as `tree_search_matches` does for
  the search.
- **`source` filtering.** Only `sources=None` — every catalogue — has been
  run. An empty list is a different input again: it short-circuits to "nothing
  is purchasable" before Mongo is touched, and `--param sources=` cannot
  produce it on purpose.
- **`max_ppg`, `max_scscore`, `min_history`, `property_criteria`.** Other
  `termination_logic` criteria, all off by default. `max_ppg` is the one worth
  returning to, because it is the only path on which the sign of a price
  matters: `bool(ppg)` makes a negative price terminal, while `0 < ppg <=
  max_ppg` does not.
- **`custom_buyables`.** The explicit list, which is an `or` with this answer
  and so can only add. Exercised by `tree_search_matches`, not here.
- **The other seed profiles**, and the three buyables files individually.
- **Rows whose `ppg` is a string.** `PricerResponse` validates one, because
  pydantic's lax mode coerces, and upstream then reads the price from the raw
  body — so it would reach the tree as a string: terminal via `bool("1.0")`,
  and fatal to `rxn["ppg"] < chem["ppg"]` later. None of the 250 molecules had
  one (`price_is_a_string: 0` on both arms). The rule is encoded and untested
  against real data.

## How to re-run it

```
nix run ./verify# -- experiment run askcos verify/experiments/pricer_matches.py
```

Against a recording: nothing yet, because there is no port to check against
one. The rules themselves are covered by `verify/tests/test_pricer.py`, which
runs in `nix flake check` and pins every behaviour above — including the two
this page describes as corrections.
