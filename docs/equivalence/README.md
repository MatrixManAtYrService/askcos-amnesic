# Equivalence, component by component

The table in the [top-level README](../../README.md#what-is-in-the-tab-and-why-to-believe-it)
gives one number or phrase per component. Each links here, to a page that
says what stands behind it.

The question a page answers is the one a user has before trusting an answer
from the tab: **if this differs from upstream ASKCOS, is that rounding or is
it a degradation?** So a page states a bound, says where the bound comes from,
and says what was not checked.

## Times taken on the fermenter

Until 2026-12-08 the fermenter's CPU was held at 500 MHz, from a date
nobody knows. The one experiment run again since (`tree_builder_in_tab`,
run 98 against run 95, the same answers and digest) took 69 s where it had
taken 478 s for the Tree Builder, and 5.2 s where it had taken 36.7 s for
One Step. So a time on these pages that was taken on the fermenter before
that date is likely slow by about seven times, and none has been taken
again. Times taken on a laptop are not affected, and neither is any
agreement result: those compare answers.

## The pages

| Page | Component | Headline |
|---|---|---|
| [chemistry.md](chemistry.md) | RDKit and `rdchiral_cpp` under Emscripten | identical fingerprints, canonical SMILES and precursors, 76/76 |
| [inference.md](inference.md) | ONNX conversion and ONNX Runtime Web | 6.3e-5 on logits from conversion; 5.7e-6 more from the browser runtime |
| [retro_template_relevance.md](retro_template_relevance.md) | the one-step retro model | same answers 76/76, scores within 1e-4, 1 template set aside |
| [scscore.md](scscore.md) | synthetic complexity | within 5.2e-7 of the service, 76/76; upstream differs from itself by 4.3e-7 |
| [fast_filter.md](fast_filter.md) | the plausibility filter | the same keep-or-discard decision 287/287; scores within 3.9e-6 |
| [expand_one.md](expand_one.md) | one retrosynthetic step: the orchestration around the models | 2,025 outcomes over 75 molecules, the same precursors in the same rank order with the same properties and ranks; scores within 4.4e-16 relative, over a recording of upstream's own callees |
| [live_expand_one.md](live_expand_one.md) | one retrosynthetic step with nothing of upstream's in the loop | the same precursors as the running stack for 73 of 75 molecules, every leaf inside its own bound; upstream's retro service failed on the other two; precursors upstream scores exactly equal come out in a different order, which is `rdchiral_cpp`'s hash set and not rounding |
| [live_search.md](live_search.md) | a search with nothing of upstream's in the loop | the same chemicals and reactions as the running stack in 48 of 48 searches and the same routes in 46; the other two are one target at the 200-route cap, where two routes upstream's filter scores exactly equal are one float32 step apart in the port's; upstream's planner over the port's expansions agrees in all 1,300 searches |
| [tab_search.md](tab_search.md) | a search in a browser tab, held to the same search under node | the same answer in headless Chromium as under node, 12 of 12 searches at 30 iterations, by content hash with no tolerance; the state file the tab saved replays with the crates alone to the tab's digest |
| [frontend.md](frontend.md) | upstream's own frontend on the page's runtime | built from upstream's source with its API client's `fetch` repointed; One Step and a Tree Builder search run in headless Chromium with no server, and what was saved replays to the page's digest. The routes it needed around a search are listed with where each answers less than upstream's |
| [routes.md](routes.md) | those routes, against upstream's gateway | 50 steps asked of both: 44 the same, 6 different only as documented; a saved result standardised to the same figures. The first run found six faults in the port and three wrong statements about upstream, all corrected. Upstream's asynchronous paths could not be asked |
| [session.md](session.md) | a session saved in one browser and loaded in another | the second browser, started from nothing, shows the same result to the same digest and never loads the model; the runtime loads in parts and the page is ready in 0.5 s |
| [view.md](view.md) | the amnesic view's controls, the page against what it says | five claims confirmed in headless Chromium: a heavy set waits to be allowed, a file merges, a stale file is named, forgetting leaves nothing, a debug recording is read by the comparison's reader. The driver's first run found one fault |
| [guest.md](guest.md) | a guest session at askcos.mit.edu beside this build, by looking | a list, not a bound: one step of paracetamol with `reaxys` gives 175 of MIT's 176 precursors with the same scores; sixteen visible differences, most of the first impression from three (the starting template set, a fixture catalogue by default, no precedent counts) |
| [lan.md](lan.md) | the site as one bundle, served to another machine | over HTTPS with the isolation headers, a laptop's browser with no name resolving ran a search and showed a saved one, asking nothing of any other host. Not yet done by a person with the cable out |
| [pistachio.md](pistachio.md) | a second, general template set by the same pipeline | orchestration and planners agree exactly; model scores within 5.2e-4, which moves the probability cut: 6 of 927 routes only upstream's; 4.4 GB in a tab, so it waits to be allowed |
| [reaxys.md](reaxys.md) | upstream's default template set by the same pipeline | everything compared agrees: 977 precursor sets in the same order, 75 of 75 molecules; model scores within 1.7e-5; 2,603 of 2,603 routes over 48 searches; 1.45 GB in a tab, so it loads without asking |
| [hosted.md](hosted.md) | the site under a path on one static host, its data by hash on another | on a stand-in for the two hosts, not on the real ones: one step and a search answered; a second visit with the data's host stopped gave the same answers from origin storage and asked no other origin; an altered chunk was refused naming its host, and with no honest host the question failed naming file, chunk and host. Faults that show only under a path found and fixed. The earlier browser experiments re-run, all confirmed |
| [first_screen.md](first_screen.md) | the first screen, a configuration carried in a link, and running with no host | on a stand-in for the two hosts, and on the real ones (a bare visit, the same browser again with no network at all, the `reaxys` link): nothing fetched before approval; with both hosts stopped after Run a step and a search answered; a link asking for `reaxys` opened to a planner answering with it; a second visit went straight through; an altered chunk refused by name, and with no honest host no Run. The earlier browser experiments re-run, all confirmed |
| [step5.md](step5.md) | the rest of the guest list: a search by the clock, precedent counts, a molecule's abbreviations | a clocked search is kept as the count it reached and replays; the historian's route as upstream's over BKMS's counts, and 4-aminophenol's Reaxys counts as MIT shows; reacting atoms stand, by decision |
| [step6.md](step6.md) | a world saved to a folder, and built from one | 236 MB, a configuration and a session saved from one browser; a fresh one built from the folder with the data's host stopped: the same dataset hashes, session and answers, no other origin asked |
| [context_recommender.md](context_recommender.md) | reaction conditions: the v1 model, a module chosen on the first screen and run in a worker of its own | 310 reactions, eighteen conditions each: the same solvents, reagents and catalysts in the same order as upstream's service; scores within 3.3e-5, temperatures within 1.5e-4 degrees; the four requests upstream fails, failed |
| [forward_wldn5.md](forward_wldn5.md) | the product of a reaction: WLDN5's two networks, the search between them and the chemistry either side, a module in a worker of its own | 646 requests of upstream's service, both trained models: the same first product in every one and the same list in 630; under 1e-3 of the probability moved in all but one, a tie at a cut; the 26 requests upstream fails, failed. Upstream's editing reads a freed bond, and the port reads it as Linux does |
| [atom_map_rxnmapper.md](atom_map_rxnmapper.md) | the atom mapper, and one step's reacting atoms: IBM RXNMapper as a converted graph, its tokenizer and mapping ported, a module in a worker of its own | 287 reactions against a recording of upstream's own interpreters, not the running service: the same input to the network, mapping, mapped reaction and reacting atoms in every one; confidence within 2.7e-6; one renumbered reactant written in another order, atom for atom the same |
| [tree_search.md](tree_search.md) | the MCTS tree builder: selection, termination, route enumeration | the same graph, the same steps, the same routes and no score difference at all — over a buyables list and over the seeded catalogue, both arms on one recording of upstream's own callees |
| [retro_star.md](retro_star.md) | the Retro* planner: costs, the frontier, per-occurrence nodes | the same graph, steps, questions and four routes as upstream's own planner, with no score difference at all; the value network is refused, not stood in for |
| [pricer.md](pricer.md) | the price lookup that ends a search | a headless browser tab agrees with the running service, 250/250 decisions and 200/200 prices exactly, over a 5.42 MB Parquet it downloaded over HTTP and counted 739,719 rows in — the same rows the collection holds |

## What a page has to say

A number appears in the README table only once its page has all of these.

1. **What replaces what**: upstream's implementation and version, ours, and
   which kind of replacement it is (ported, compiled, converted, external).
2. **The claim**: what "the same" means for this component, in the order the
   claims are judged. Inputs before outputs, so a difference has an address.
   Where upstream reaches the same answer by more than one of its own paths,
   which path is the reference, and what the others measured — "equivalent to
   upstream" is not one statement when upstream is not one number.
3. **The bound, and why it is that size**: the measured worst difference, the
   tolerance the check enforces, and the reason the tolerance cannot be
   tighter (float accumulation order, a conversion's rounding, a version
   difference). A tolerance without a reason is a place for a bug to hide.
4. **Over what**: the corpus, its size, and which machine and architecture
   the reference ran on.
5. **What was set aside**: every allowance, counted, with its cause.
6. **Why the check can fail**: the negative test, or the deliberate breakage
   that was caught.
7. **What is not covered**: models, inputs or paths the comparison never
   reached.
8. **How to re-run it**.

## Two levels of evidence

They are not interchangeable, and a page says which it has.

- **Against a recording or a transcription.** A `nix flake check` compares
  the port with upstream's recorded answers, or with upstream's arithmetic
  re-run outside the service. Runs anywhere, in a sandbox, on every change.
- **Against the running service.** An experiment under `verify/` stands
  upstream's own stack up on x86_64, at upstream's own pins, and puts the
  same question to both. This is the stronger statement, and the one that
  gets re-run when an upstream version moves.

A component is ✅ in the README when the second has confirmed it, and ◑ when
only the first has.

## Upstream against itself, where it is available

The most useful number on a page is often not ours. Where upstream offers two
routes to the same answer, or two machines run the same reference, comparing
those gives the floor: a tolerance tighter than that would refute upstream
against upstream, and a port inside it is as close as the question allows.
`scscore` and `fast_filter` have both readings measured, and they point
opposite ways: scscore's port is closer to upstream's single route and
fast_filter's to its batch route, which is the one the search calls.
`inference` has the conversion's and the runtime's separately for the same
reason.
