# A guest at askcos.mit.edu, beside `nix run .#amnesic-site`

> **Times.** Any time on this page taken on the fermenter before 2026-12-08
> is slow by about seven times: its CPU was held at 500 MHz
> ([the index](README.md#times-taken-on-the-fermenter) says what was
> measured). Laptop times and every agreement result stand.

**Headline: asked the same one-step question with the same template set,
the two give the same chemistry: 175 of MIT's 176 precursors for
paracetamol, with model scores and plausibilities equal to the digits
shown. What a visitor sees still differs in sixteen listed ways, and three
of them account for most of it: the build starts from another template set,
it is served with a six-row catalogue unless told otherwise, and it has no
precedent counts.**

This page is a list and not a comparison with a bound. It is the to-do list
for step 5 of PLAN.md's "The order from 2026-12-07", made by looking, on
2026-12-07, in one browser with a guest session at askcos.mit.edu in one tab
and the site from `nix run .#amnesic-site` (commit `dcf229f` with `reaxys`
added, uncommitted) in another.

## What was the same

- **One step of paracetamol**, `reaxys`, 1,000 templates, 0.999, the
  filter at 0.001, reacting atoms not asked for; the body upstream's
  frontend posts, sent to both.

  | | MIT | this build |
  |---|---|---|
  | precursors | 176 | 175, all among MIT's |
  | acetamide + 4-aminophenol | model 0.0839, plausibility 0.917 | 0.0839, 0.917 |
  | 4-methoxyacetanilide | 0.0786, 0.167 | 0.0786, 0.167 |
  | acetic anhydride + 4-aminophenol | 0.0752, 0.990 | 0.0752, 0.990 |
  | acetyl chloride + 4-aminophenol | 0.0310, 0.985 | 0.0310, 0.985 |
  | SCScore of the first | 1.37464829 | 1.37464845 |

  The one precursor only MIT has is its last by model rank, 176, with a
  model score of 4.0e-6. Category: the probability cut, as in
  [pistachio.md](pistachio.md).
- The planner's display settings (`ippSettings`, `tbSettings`,
  `visjsOptions`) are identical, key for key.
- MIT's status page counts 739,719 buyables, the number of rows in the
  catalogue this project exports ([pricer.md](pricer.md)).
- Both footers say 2026.10.

## What differs

Kinds: **default** (a setting the build starts from), **data** (a file not
shipped or not loaded), **module** (not ported), **shell** (this project's
own surroundings), **chosen** (a difference meant to stay).

The fifth column says where each stands now. What closed them is in
[step5.md](step5.md) and [first_screen.md](first_screen.md).

| | A guest at MIT | This build, 2026-12-07 | Kind | Since |
|---|---|---|---|---|
| 1 | the planner starts on `reaxys` | starts on `bkms_metabolic` (`web/frontend/defaults.js`); `reaxys` answers since today but is not the default | default | **Stands, chosen.** A bare visit is offered the sets anybody may use; `reaxys` is CC BY-NC and is a link or a tick away (step 4) |
| 2 | a search is bounded by `expansion_time: 30` and `max_iterations` is null | `max_iterations: 30` | default | **Closed 2026-12-10**: the same two values. A search with no count runs by the clock and is kept as the count it reached |
| 3 | `return_reacting_atoms: true` on every one-step expansion | `false` unless the atom mapper was chosen on the first screen, and then `true`; asked with `true` where it was not chosen, the build answers 422 naming the module | module (`atom_map_rxnmapper`) | **Closed 2026-12-12** for a visitor who chooses the module ([atom_map_rxnmapper.md](atom_map_rxnmapper.md)): every precursor mapped, the target's changing atoms said. It stood, named, from 2026-12-10 until then. Not yet compared with MIT's highlight by looking |
| 4 | prices: acetamide $0.2/g, 4-aminophenol $1/g | every price 0 and `/api/buyables/lookup` empty: with no catalogue argument the site serves its six-row fixture | data, and the cheapest to close | **Closed 2026-12-09** on the hosted site: the vendors' catalogues are its buyables ([first_screen.md](first_screen.md)), and both prices are MIT's. A site run on a laptop with no catalogue argument still has the fixture |
| 5 | so `precursor_score` is -0.0143 for the first precursor, and the order starts 4-methoxyacetanilide, acetamide + aminophenol | -730 for the same precursor, and the first two are the other way round | follows from 4 | **Closed 2026-12-10**: -0.0143 for the same precursor, and the first two in MIT's order |
| 6 | "9262 precedents as reactant, 2078 as product" on 4-aminophenol | 0 and 0 for everything | data (the historian) | **Closed 2026-12-10** for a visitor who ticks Reaxys's counts: 9262 and 2078. Unticked, 0 |
| 7 | six template sets: also `pistachio_ringbreaker`, `reaxys_biocatalysis`, `uspto_higher_level` | three | data | Stands; said on the first screen |
| 8 | five of the six sets carry attributes `ring_delta`, `chiral_delta` | no set carries any | data; not looked into | Stands; not looked into |
| 9 | buyables sources CB, CS, EM, LN, MC, SA | CB, CS, LN, MC, SA, none | data; not looked into | **Closed 2026-12-09**: the six, on the hosted site. "none" was the fixture's; the real catalogue has no row without a source |
| 10 | 35 modules ready | 6 | module | Stands; the amnesic view lists them |
| 11 | Server Status shows workers, collections and models | its two requests, `status/celery/get` and `status/database/get`, are answered 501 | module | Stands |
| 12 | the frontend's configuration has ten keys, turning on the name resolver and image-to-SMILES (an image button in the search bar) | an empty list, and no such button | default | Stands: both need a module not ported |
| 13 | structures drawn with abbreviations (NHAc, OMe) | atoms drawn out | module (drawing); seen on different molecules, not the same one | **Closed 2026-12-10** for a molecule: the same groups condensed as RDKit in Python condenses them. Highlighting, alignment and the rest of upstream's drawer stand |
| 14 | the address is `/network?tab=IPP` | the same address moves to `/amnesic/#/network?tab=IPP` under a bar; `/` opened with no bar at all, where the README says it goes to `/amnesic/` (a browser that had visited earlier builds, so possibly an old service worker; not run down) | shell | **Not reproduced 2026-12-10**: a fresh browser opening the live site at its root reached the shell and ran. The bar is the shell's, and stays |
| 15 | "Logged in as guest_" and an id | "guest" | chosen | Stands, chosen |
| 16 | the page asks Google for fonts and for its tag manager | asks no other host | chosen | Stands, chosen |

Also different and not understood: the footers' commits (`6748dc48` there,
upstream `c768e56` here). They may name different repositories.

## What this says about the order of work

- 4 and 5 need no port: serve the real catalogue by default. Until then
  every ranking a newcomer sees is in another order than MIT's.
- 1 needs `reaxys` compared with upstream (step 2) and then one line.
- 2 is the wall-clock bound; 3 is the atom mapper; 6 is the historian as
  Parquet; 13 is drawing. All four were known and are confirmed as things a
  guest sees in the first minute.
- 7, 10 and 11 are what the init screen and the capabilities list say out
  loud; they are not to be closed before the demonstration.

## What is not covered

- **A first visit.** Both browsers held settings from earlier use. MIT's
  were upstream's compiled defaults as [frontend.md](frontend.md) records
  them; this build's had been changed by hand, so its starting values are
  read from `defaults.js` and were not observed.
- **One molecule**, and only five of its precursors compared by score
  (those in both sides' first eight); the rest by presence.
- **The build's own interface.** Its answers were taken by posting to its
  routes from the page, not by clicking One Step. MIT's were taken both
  ways.
- A tree search on either side; every page but the planner, the home page
  and Server Status; the template's record (`/api/template/lookup`).
- Timing. MIT answered in 3.9 s polled once a second; this build in 2.5 s.
  Neither is a measurement.

## How to look again

```
nix run .#amnesic-site      # then http://127.0.0.1:8096/network?tab=IPP
```

and https://askcos.mit.edu/network?tab=IPP in another tab. The settings are
in each page's `localStorage`; the one-step body is
`interactive_path_planner_settings` with `smiles` added.
