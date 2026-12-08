# The pricer: is this molecule purchasable?

> **Times.** Any time on this page taken on the fermenter before 2026-12-08
> is slow by about seven times: its CPU was held at 500 MHz
> ([the index](README.md#times-taken-on-the-fermenter) says what was
> measured). Laptop times and every agreement result stand.

**Headline: a browser tab agrees with the running service — 250/250
decisions, 200/200 prices at a worst difference of 0, over a 5.42 MB file the
page downloaded over HTTP and counted 739,719 rows in for itself.**

Five things are claimed below, each a different claim, and the point of having
five is that they fail separately:

| | What it says | Status |
|---|---|---|
| `rules` | the sentences written after reading upstream's Python are true of the running service | ✅ run 49 |
| `catalogue_matches` | the Parquet file holds every row the collection holds, and the same answers | ✅ run 49, all 739,719 rows |
| `parquet` | those rules, over that file, answer as the service does | ✅ run 49 |
| `port` | **DuckDB-WASM and `modules/pricer`** — the code the tab carries — answer as the service does | ✅ run 49 |
| `tab` | that same code **in a headless browser**: engine in a worker, extension over HTTP, catalogue over HTTP | ✅ run 49 |

The last two are the pair worth reading together. `port` runs under node, with
the blocking API, the extension found in a HOME-shaped directory and the
catalogue read off a local disk; `tab` changes all three of those and nothing
else — same SQL file, same crate. So a difference between them would be about
the place, and a difference between either and the service would be about the
code.

## What replaces what

| Upstream | In the tab |
|---|---|
| `Pricer` / `MongoPricer` (`askcos2_core/utils/pricer.py`) over a Mongo `buyables` collection | **ported**: DuckDB-WASM over a 5.42 MB Parquet file, with the lookup rules in `modules/pricer` |

So the "how" is **ported**, and the reason it is on the critical path is not
difficulty — the lookup is a few lines of Python with no model in it — but
consequence: the pricer is the search's **terminating condition**. Under the
default `termination_logic` of `{"and": ["buyable"]}` a chemical node is
terminal if and only if `bool(ppg)`, so a disagreement here does not move a
score, it changes the *shape* of the tree, and from there the two searches ask
different questions and every later difference is downstream of this one.

**Why DuckDB for this, when a hash map would do.** The buyables want an exact
match on one string column. DuckDB-WASM is 34 MB of engine plus a 3.0 MB
Parquet extension, against 5.42 MB of data — six or seven times the page
weight of what it reads. It was chosen anyway, on 2026-12-01, for uniformity:
one engine and one access pattern across every component costs less to hold in
your head than three, and the historian and template collections will want
real queries. The optimisation is deferred, not ruled out, and PLAN.md's phase
3 records which measurement would reopen it.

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

**Zero.** Worst price difference 0.0 over 200 prices, tolerance 1e-9, on all
three of the `rules`, `parquet` and `port` arms.

The tolerance is not a float-accumulation argument, because there is no
arithmetic here: a price is a decimal currency amount stored as a double and
returned unchanged. 1e-9 is a representation allowance. That the Parquet arm
also reaches exactly 0 is the interesting half — the conversion from Mongo's
BSON doubles through Python floats to Parquet's float64 was the place a
difference could have entered, and it did not.

## Over what

| | |
|---|---|
| Catalogue | **739,719 rows** from four buyables files, seed digest `b6c51d734035` |
| File | 38.88 MB with every column; **5.42 MB** for the three the pricer answers with |
| Corpus | 250 molecules: 200 sampled from the catalogue, 50 deliberate misses |
| Machine | x86_64, upstream's own stack at upstream's own pins |
| Run | 48 (`pricer_matches.py`, no parameters), commit `4b15a3c` |

**The corpus is built, not written, and it has to straddle.** The pricer's
answer space is `{hit, miss}`, so a corpus landing entirely on one side is a
vacuous probe: all misses is indistinguishable from a pricer outage agreeing
with a pricer outage, since upstream returns `0.0` for a refused connection;
all hits never tests the miss that keeps a node non-terminal.
`compare.judge_pricer` refuses both. The 200 hits are every 3,698th row of a
`smiles`-sorted scan — spread rather than clustered, so one vendor's block
cannot supply every case — and the 50 misses are *mangles of those same
strings*, each checked against the catalogue and kept only if really absent. A
near-miss is the interesting miss: it is what a canonicaliser disagreement
looks like from the pricer's side.

**And the corpus is named after its contents**, because run 42 proved a name
is not enough: a stage whose arguments were the seed digest and a filename
restored run 40's answers over run 42's corpus after the sampling rule changed
underneath both. Every stage that consumes the corpus is now handed the
molecules themselves.

## The catalogue is defined by a collapse, not a copy

This is the part that had to be read rather than assumed. `deploy.sh` drops
`buyables`, loads the first of four `json.gz` files and **upserts** the other
three; `mongoimport --mode upsert` with no `--upsertFields` matches on `_id`,
so the collection is "last writer wins in load order". Upstream's `_id` is a
sha256 over the compound *and* the vendor, so a molecule two vendors sell gets
two rows on purpose, and only a repeated `(compound, vendor)` pair collapses.

`askcos_verify.buyables` reproduces that from the same bytes through the same
parser, and the census is the claim:

| | |
|---|---|
| Documents read | 744,180, from `mcule` 219,314 · `chembridge` 14,609 · `chemspace` 229,788 · `buyables` 280,469 |
| Rows written | **739,719** — exactly `count_documents({})` |
| Replaced by a later file | 4,461 |
| Documents with no `_id` | 0 (refused if there were: the historian files have 12,796, which is how a wiring mistake was caught) |
| Non-numeric prices | 0 |
| Rows priced at or below zero | 0 |
| Rows whose `smiles` is `""` | 3 |

### Four things that were "not covered" and are now measured

Over all 739,719 rows rather than over 250 molecules:

- **No row's price is a string.** The fragility stays written down — pydantic
  coerces `"1.0"`, upstream reads the price from the raw body, and a string
  would reach the tree as a string — but with this data it is unreachable, and
  the Parquet cannot hold one at all because the conversion refuses it.
- **No row is priced at or below zero**, so the `bool(ppg)` versus
  `0 < ppg <= max_ppg` divergence below is unreachable too. It was still
  worth encoding: `expand_one`'s port had it as `ppg > 0.0` while its own
  relevance heuristic had it as `!= 0.0`, so the port disagreed with upstream
  *and with itself*, and no test caught it because no data reaches it.
- **3,633 of 423,410 molecules (0.9%) are tied at their lowest price**, and
  **every one of those ties spans two different sources** — so a tie is never
  one that could not matter.
- **Upstream sells the empty molecule for $15.** Three rows carry
  `smiles: ""`, priced 100, 15 and 94. `canonicalize("")` returns `""` and
  `lookup_smiles`'s `or smiles` fallback keeps it, so the lookup answers. The
  conversion keeps those rows rather than refusing them, because refusing
  them would *be* the disagreement.

### Which columns ship

| Column | Compressed | |
|---|---|---|
| `_id` | 25.15 MB | upstream's sha256 per row: random hex, so it does not compress, and two thirds of the file |
| `properties` | 5.56 MB | vendor links; nothing on the default search path reads them |
| `smiles` | 3.44 MB | |
| `arrival`, `ppg`, `source`, `file`, `lead_time` | 4.71 MB | |

So the page gets **5.42 MB** — `smiles`, `ppg`, `source` — and the full file
is the verification artifact, where a difference against Mongo has an address.
That the slim file says the same thing as the full one is *compared*, not
argued: `buyables.projects` walks the two files **by position**, so a dropped
column that quietly reordered rows — and so moved a tied molecule's vendor —
would be a refutation. Run 44: 739,719 rows both sides, 0 differ.

Row-group size turned out not to be a lever: 10,000 and 50,000 rows give the
same size and the same lookup time, while 200,000 is three times slower per
point lookup.

## The implementation, and what is not yet claimed about it

Three pieces, and the seams are deliberate:

| | |
|---|---|
| `modules/pricer` | the rules, over rows handed to it. 16 tests, including rows a real catalogue is not allowed to contain |
| `nix/pricer/catalogue.mjs` | the SQL, which takes a `query` function and does not know which DuckDB API ran it: node passes the blocking one, the page the async one |
| `nix/duckdb` | the engine, pinned, with Arrow and its dependencies bundled offline, in a node target and a browser one |
| `nix/browser/pricer.{html,mjs}` | the page: the engine in a worker, the extension installed from this origin, the catalogue over HTTP |

Everything in `catalogue.mjs` is `async` and awaits its `query`, which is the
whole cost of serving both APIs from one copy of the SQL — an `await` on the
blocking API's bare rows is a microtask, and a second copy of the SQL would
have been a second thing to keep in step.

**Batched, with no single-molecule entry point.** A scan costs the same
whether it answers one molecule or a thousand, and a convenience function for
one molecule is how a loop over one-at-a-time scans gets written by accident.

**Parquet is not in the engine.** At duckdb-wasm 1.32.0 `read_parquet`
autoloads a 3.0 MB extension from extensions.duckdb.org on first use. That is
a runtime fetch from a third party in a repository whose inputs are pinned, so
the extension is pinned too and laid out as the HOME-shaped tree DuckDB
searches before it reaches for the network, with autoinstall and autoload
turned **off** — a missing extension is an error on the `LOAD` rather than a
download. `nix build .#pricer-smoke` proves it offline: it writes its own
fixture with `COPY ... TO ... (FORMAT PARQUET)` inside the nix sandbox, where
there is no network at all.

A browser has no HOME to search, so the page gets the same pinned file a
different way: the static host that served the page also serves a
repository-shaped directory, the page says `SET custom_extension_repository`
and then `INSTALL parquet` **explicitly**, and autoinstall and autoload stay
off exactly as under node. One fetch can happen and it goes to this origin;
extensions.duckdb.org is not reached from either place. (It is still needed on
the fermenter's outbound allowlist, because that is where the pin is *built*.)

**Measured, run 49**: 250 molecules, 200 purchasable, 489 catalogue rows
matched, every decision and every price the same as the service's, and the
same 2 ties set aside — on *both* runner arms, node and the tab, with
identical statistics down to the cheapest price found (0.23).

The numbers each printed while its engine was already loaded, and **not** as
a performance claim — one cold query each on a box running three VMs:

| | node (`port`) | a headless tab (`tab`) |
|---|---|---|
| engine up | 4,662 ms | 4,556 ms |
| the catalogue in hand | read off disk | 104 ms over HTTP |
| one query, all 250 molecules | 1,723 ms | 1,569 ms |
| the rules over the rows | — | 44 ms |

What the tab adds beyond agreeing: it counted **739,719 rows** in the file it
had downloaded itself, so the catalogue claim is about the bytes that crossed
the wire and not only about the file the conversion wrote.

Three runs were spent getting here and the failures are worth more than the
success. Run 45 died in the `parquet` arm with a bare `FileNotFoundError`,
because the conversion wrote its files on the workload's volume: the stage is
keyed on the seed digest, so a later run *reused* it, and the checkpoint
restore every run does had already rolled those files away. Keyed reuse and a
rollback-able output are a contradiction; the files moved to `state/`. Runs 46
and 47 then died in this arm with `curl: (22) ... 403` on the pinned
extension — the second one *after* the host had been added to the allowlist,
because an attach reads that list once when it starts and the one holding the
tunnel was three days old.

The browser arm cost one bug of its own, and it is the kind worth writing
down: the worker fetches the engine, so a relative `./duckdb/duckdb.wasm` was
resolved against `/duckdb/duckdb-worker.js` and asked the host for
`/duckdb/duckdb/duckdb.wasm`. The 404 does not reject — the page simply never
becomes ready — so the only evidence was one line in the server's log. The URL
is absolute now, with the reason beside it, and `tab pricer` exists so that
the next failure of this shape costs seconds instead of a run.

## What was set aside

| Set aside | Count | Cause |
|---|---|---|
| Molecules excluded from the `catalogue` claim | 2 of 250 | the lowest price is shared by two or more rows, on every arm alike |

`MongoPricer.lookup_smiles` is `min(cursor, key=...)` over an **unsorted**
`find`, and `min` keeps the first of the equal minima — so for a tied molecule
the `source` and `properties` are whichever row Mongo's storage layout yielded
first. A claim about those would be a claim about storage layout. The price is
still claimed: the minimum is the minimum whoever sold it.

The Parquet's own order is `(smiles, arrival)` — deterministic, and explicitly
**not** claimed to be Mongo's. The port's `lowest` keeps the first of the equal
minima for the same reason upstream's does, so that it is wrong in the same
way rather than tidier.

The exclusion is **read out of the catalogue and stamped onto both arms**, by
`pricer.with_ties`, and that is a correction rather than a design. Run 38
refused it the other way: the lens filtered on a field only the rules arm
could fill, since upstream's service returns one row and never says how many
matched. The two arms' lenses then yielded different sets of keys and the
comparison reported "the same molecule was answered from different catalogues"
about molecules neither arm had disagreed about. **What a claim covers must be
computable before the comparison, from the inputs, and alike for both arms.**

## Why the check can fail

The run records the verdicts of its own instrument before the stack is built:

| Deliberate breakage | Must be |
|---|---|
| an implementation against itself | confirmed |
| one molecule's buyability flipped | refuted |
| one price moved, decision unchanged | refuted on `prices`, **confirmed** on `buyable` |
| a corpus where nothing was found | refused |
| a corpus where everything was found | refused |
| the file and the collection identical | confirmed |
| one row dropped from the file | refuted |
| one row moved within the file | refuted |
| a carried field changed | set aside (not an answer the pricer gives) |
| an empty collection against a full file | refused |

The last five are the catalogue comparison's own: a row-for-row claim whose
instrument cannot see a dropped row would confirm every run.

## A reading neither arm can claim: how much of the catalogue is reachable

MCTS looks a molecule up by the canonical SMILES *its own* RDKit produced —
`Chem.MolToSmiles(mol, isomericSmiles=True)` — and the lookup is an exact
string match. So a row stored in any other spelling is **unreachable for
upstream too**: a fragility to mirror, not to fix, and one the port cannot be
blamed for. Measured by asking the same endpoint with `canonicalize=True`.

| Run | Sampled rows | Not stored canonically |
|---|---|---|
| 40 | 200 | 1 — `CC(C)(C)c1ccc(OCc2ccc([Mg]Br)cc2)cc1`, a Grignard reagent |
| 43, 44 (the current sampling) | 200 | **0** |

So the honest statement is weaker than the first version of this page's:
across two samplings of 200 rows each, one row of 400 did not round-trip. It
is not an estimate of a rate — the two samples overlap in no useful way and
neither was drawn to estimate one. **A real number needs the whole catalogue
through upstream's RDKit**, which is cheap and has not been done.

Why the Grignard row did not round-trip is not established and is not guessed
at: an unparseable row would have been found anyway, because `canonicalize()`
returns `""` on failure and `lookup_smiles` falls back to the raw string. So
RDKit read it and produced something else.

## What is not covered

- **A page a person opens.** The `tab` arm is headless chromium driven over
  the DevTools protocol, which is a browser but not a visit: no cache, one
  profile created and thrown away, and `pricer.html` on its own rather than
  the retro page beside it. The panel itself has been clicked through by hand
  on a Mac over the fixture, which is a different, weaker thing.
- **What any of it costs.** The timings above are one cold query each. Page
  weight, cold start and a bulk corpus are phase-9 measurements, and they are
  the ones that would reopen PLAN.md's choice of engine. The one number worth
  writing down now: the pricer page's assets are **37 MB** served, of which 34
  is the engine and 3.0 the parquet extension — against 5.42 MB for the whole
  catalogue, which is the cost phase 3 knowingly accepted.
- **`source` filtering.** Only `sources=None` — every catalogue — has been
  run. The empty list is a different input again: it short-circuits to
  "nothing is purchasable" before the catalogue is touched, mirrored in both
  the crate and the SQL layer, and tested in the crate but never run as an
  arm, because `--param sources=` cannot produce it on purpose.
- **`max_ppg`, `max_scscore`, `min_history`, `property_criteria`.** Other
  `termination_logic` criteria, all off by default. `max_ppg` is the one worth
  returning to, because it is the only path on which the sign of a price
  matters: `bool(ppg)` makes a negative price terminal, while
  `0 < ppg <= max_ppg` does not.
- **`custom_buyables`.** The explicit list, which is an `or` with this answer
  and so can only add. Exercised by `tree_search_matches`, not here.
- **The other seed profiles**, and the three buyables files individually.
- **Bulk corpora.** 250 molecules exercise the query path; they do not say
  what a thousand-molecule batch costs, and the batching exists for that case.

## How to re-run it

```
nix run ./verify# -- experiment run askcos verify/experiments/pricer_matches.py
nix build .#pricer-smoke                      # the runner, over a fixture, offline
nix run .#pricer-run -- <catalogue.parquet> <corpus.txt> <answers.jsonl>

nix run ./verify# -- tab pricer askcos        # the page on the fermenter, over its fixture
nix run .#browser-page -- 8098                # then open /pricer.html yourself
nix run .#browser-pricer -- answers.json [catalogue.parquet] [corpus.txt]
```

`tab pricer` is the pre-flight for the browser arm: six fixture rows, five
molecules, no Mongo, seconds. It answers the question reading the code cannot
— whether chromium, the worker and the extension-over-HTTP work on that
machine — before a run spends forty minutes re-recording upstream to find out.
`browser-pricer` with no catalogue reads the fixture the page ships, so
opening the page is enough to see it work.

The rules are covered by `verify/tests/test_pricer.py` and by
`modules/pricer`'s own tests, both of which run in `nix flake check`, and
between them they pin every behaviour above — including the two this page
describes as corrections.
