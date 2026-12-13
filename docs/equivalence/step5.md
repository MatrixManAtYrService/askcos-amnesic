# Closing the guest list

**Headline: of the sixteen ways a guest at askcos.mit.edu saw this build
differ ([guest.md](guest.md)), seven are closed: prices, the order of
precursors, the buyables' sources, the bound on a search, precedent counts,
a molecule's abbreviations, and the site's root. One is decided to stand
until after the demonstration: reacting atoms, which need a mapper that is
not ported. The rest are said out loud by the first screen and the amnesic
view, or are chosen.**

Step 5 of the plan's order from 2026-12-07. Lines 4 and 9 (prices and
sources) are in [first_screen.md](first_screen.md). This page is the rest.

## Line 2: a search by the clock

A guest's search at MIT is bounded by `expansion_time: 30` with no count of
iterations. This build refused that: a clock makes a search a function of
the machine, and a saved one could not be replayed.

It now runs. A search with no `max_iterations` is the search of one
iteration, then of two over the same recording, and so on while the clock
has not run out, which is upstream's `while elapsed < expansion_time and not
done`. What is kept is the request with the count it reached. So the clock
decides how far a search gets, once, and after that it is a search bounded
by a count like any other: it replays, it is saved, and asked again it is
answered from the store and the clock does not run a second time.

With a count given, the clock is still read and not obeyed, as before: that
is the search that is the same on every machine, and what every comparison
with upstream uses.

| | |
|---|---|
| what it costs | each pass replays the planner once more than a plain search would. Under node, three targets for ten seconds each: 9 to 11 iterations, 38 to 46 replays against 29 to 35, 0.37 to 0.40 s inside the planner against 0.26 to 0.30 s. About 1% of the search |
| the same answer | the answer of a ten-second search and of a search bounded by the count it reached are the same JSON (compared parsed: the planner's text orders some keys differently from run to run, as it always has) |
| what a bare visit starts from | the clock: `max_iterations: null`, `expansion_time: 30`, upstream's own two values. A number in the first screen's box, or in a link's `start.iterations`, bounds by count instead |
| when the clock starts | after the template sets the search names are loaded, as upstream's are before a request arrives |

A profile's `start.iterations` may now be `null`, the clock. Left out it is
still 30, so a link made before this means what it meant.

## Line 5: the order of precursors

Followed from the catalogue, as expected, and now looked at: one step of
paracetamol with `reaxys` over the vendors' catalogue, under node.

| | MIT, 2026-12-07 | this build |
|---|---|---|
| first | 4-methoxyacetanilide | 4-methoxyacetanilide, `precursor_score` -0.01387 |
| second | acetamide + 4-aminophenol, -0.0143 | acetamide + 4-aminophenol, -0.01430 |

## Line 6: precedent counts

Upstream's historian is one Mongo collection, seeded from a file a reaction
corpus. A row is a chemical, the corpus, and how often the chemical is a
reactant and a product there. A lookup sums a chemical's rows over the
corpora asked for, or over all.

Here each file is a dataset of kind `precedents`, a checkbox on the first
screen, as each vendor's catalogue is.

| On the screen | Corpus, as upstream's rows name it | Rows | Download | Ticked on a bare visit |
|---|---|---|---|---|
| `precedents_bkms` | `bkms` | 12,796 | 0.1 MB | yes |
| `precedents_reaxys` | `reaxys` | 17,562,038 | 148 MB | no: by a tick, or a link |
| `precedents_pistachio` | `pistachio` | 1,613,525 | not on the hosted site, as its template set is not | |

**The key is not upstream's.** Upstream keys a row by the chemical's SMILES
or, in the Reaxys file, by the md5 of it as a decimal number, and a lookup
asks for either. Here every row is keyed by the upper 64 bits of that md5.
One schema for every file; no structure in any file; and the Reaxys file is
148 MB where it is 347 MB under upstream's key (measured, both written).
The build fails if two chemicals of a file share a key; none do. What it
gives up: a chemical in no file is answered as one that is with a chance
of the file's rows over 2^64, about one in 10^12 a lookup.

The file is read by the DuckDB that reads the catalogue. It makes the keys
(it has an md5; a browser does not) and asks for them as literals, so that
only the row groups that can hold them are read: 7 ms for two chemicals
over BKMS's file and 23 ms over Reaxys's, in a laptop's browser.

A search stores the counts on every chemical, as upstream's does, summed
over every corpus held.

**Found on the way: upstream's frontend never gets a count for BKMS.** It
asks the historian by the template set's name, `bkms_metabolic`. The rows
of BKMS's file say `bkms`. No row matches, and the answer is zero. The port
does the same, because the port is held to upstream; the build's own check
and the fermenter's comparison both ask it that way. A candidate for an
upstream issue; not filed.

## Line 13: a molecule's abbreviations

Upstream draws through several hundred lines of its own over RDKit's
drawer. The part a guest sees first is that functional groups are condensed
(NHAc, OMe, CO2H). That part is now upstream's: atom maps cleared, then
`CondenseMolAbbreviations` over upstream's two abbreviations of its own and
RDKit's defaults, at a coverage of 0.4, before the canvas is sized.

Held to RDKit in Python (2025.03.6), asked the same: eleven molecules, the
same bonds left in each drawing. It is the structure that is compared and
not the picture.

Still RDKit's drawer alone: a mixture drawn as one picture and not one a
fragment side by side, alignment to a reference, highlighting, the
annotated drawing, upstream's labels for abstracted atoms, PNG.

## Line 14: the site's root

Not reproduced. A fresh browser opening the live site at `/askcos-amnesic/`
went to the shell, was shown the first screen, and ran. The earlier
sighting was in a browser that had visited older builds.

## Line 3: reacting atoms, which stands

Upstream's frontend asks for `return_reacting_atoms: true` on every
one-step expansion. That runs `atom_map_rxnmapper` over each precursor: an
ALBERT transformer behind a pip package that fetches its own weights. A
search never obeys the flag, at upstream or here.

Decided 2026-12-10: not before the demonstration. It is a model port of the
kind phase 8 puts in its third group, the weights' terms are unread, and
what a guest loses is the highlight of the atoms that change in a drawn
precursor, not a route or a number. The frontend's default here stays
`false`, and asked with `true` the build says "not in this build" by name.
It is the first candidate for the rule each port now follows (PLAN.md,
phase 8).

**Changed 2026-12-12.** The mapper was ported at the user's asking
([atom_map_rxnmapper.md](atom_map_rxnmapper.md)). Two things above turned
out otherwise when read: the weights are inside the `rxnmapper` wheel,
which is MIT, and are 3 MB; nothing is fetched from anywhere else. One
step now answers with reacting atoms where a visitor chose the module, and
the frontend's default is `true` there and `false` elsewhere.

## The claims

All on the fermenter, 2026-12-10. Every claim of every run below is
confirmed.

| Run | Experiment | At | What it holds |
|---|---|---|---|
| 121 | `hosted_site` | `438aacf` | ten claims. The three new here: a search with no count runs by the clock and is kept as the count it reached (asked for 4 s: 4.5 s, 5 iterations, asked again the same answer in 17 ms and no second run); paracetamol drawn through the frontend's worker has 8 bonds of its 11, the amide NHAc; a bare visit holds BKMS's counts (ethanol 7 and 3), nothing for Reaxys, nothing asked by the template set's name, and by the guest link Reaxys's (4-aminophenol 9262 and 2078, MIT's). The guest link: 474 MB, and searches for thirty seconds |
| 122 | `gateway_routes_match` | `343f024` | upstream's gateway and the port's, asked the same: 49 steps the same, 5 different only as documented, none otherwise. The historian is five of the steps: plain, by corpus, as the frontend asks, `canonicalize` in the body, and in the query |
| 123 | `tab_search_matches` | `343f024` | 12 searches in a tab have the answer they have under node, counts stored on every chemical; the state file replays to the tab's digest |
| 114 | `search_live_matches` | `a0ec8da` | upstream's planner and the port's agree over the port's live expansions: 1200 searches by MCTS, 100 by Retro* |
| 115 | `session_survives` | `81d0c65` | both claims |
| 119 | `amnesic_view` | `438aacf` | five claims |
| 120 | `tree_builder_in_tab` | `438aacf` | four claims: upstream's own Tree Builder button, 118 trees, 32 s from the button |

The commits after a run's own change what the run does not read: `81d0c65`
the historian's route and what the node gateway lists, `0e3034c` and
`343f024` which data a driven page holds.

**What the runs refuted on the way, and what was done.**

| Run | Refuted | Which was wrong | Fix |
|---|---|---|---|
| 113 | the historian, asked with `canonicalize` in the body | the port: upstream reads it from the query and ignores the body | the port reads the query; both ways are now steps |
| 113 | backend status | the node gateway the comparison asks listed one set of the three it held | it lists all |
| 116, 118 | a tab's search is node's (0 of 12) | the comparison's two arms: node held BKMS's counts and the driven pages held none | both pages hold them |
| 117 | template sets: upstream 1, the port 3 | the comparison: this stack's Mongo is seeded with one set's templates while its model server holds three | compared over the sets upstream lists |

## What is not covered

- **Thirty seconds on a visitor's machine.** The clock was run for 4 and 10
  seconds. How many iterations thirty seconds is on a phone, and whether
  that finds routes, is not measured.
- **The frontend's own Tree Builder button by the clock**, beyond the
  browser experiment that presses it.
- **Reaxys's counts in a search, against upstream.** The fermenter's
  upstream is seeded with BKMS's file only. The Reaxys file is held to the
  one number MIT showed.
- **Memory with Reaxys's counts loaded.** The file is 148 MB in the
  engine's worker; the page was not measured with it.
- **`precedents_pistachio`**, built by the same rule and checked by the
  build's guards, and served nowhere.
- **Drawings as pictures.**

## How to re-run it

```
nix flake check
CHROMIUM=/path/to/chromium nix run .#browser-hosted -- answers.json
nix run ./verify# -- experiment run askcos verify/experiments/hosted_site.py
nix run ./verify# -- experiment run askcos verify/experiments/gateway_routes_match.py
```
