# Upstream's frontend on the page's runtime

> **Times.** Any time on this page taken on the fermenter before 2026-12-08
> is slow by about seven times: its CPU was held at 500 MHz
> ([the index](README.md#times-taken-on-the-fermenter) says what was
> measured). Laptop times and every agreement result stand.

**Headline: upstream's own frontend, built from its source with its API
client's `fetch` pointed at the page, ran a one-step expansion and a tree
search in headless Chromium with no server behind it: 58 precursor sets drawn from One Step, and a 30-iteration search whose 200 trees the Tree Explorer showed, replaying from the saved state file to the same digest. Nothing
here compares the routes with upstream's gateway; [routes.md](routes.md)
does, and corrected three things this page used to say.**

[tab_search.md](tab_search.md) asked the runtime in upstream's words from a
test page. Here the page is upstream's frontend and it is used as a person
uses it. Upstream's stack is not asked anything. What is checked is the fit:
that every call the frontend makes on the way to a result is one the page
answers, in a shape the frontend can read.

## What replaces what

| Upstream | Here |
|---|---|
| the frontend, served by nginx | the same source at the flake's pin, built by its own `vite build`, with the four changes below (`nix/frontend`) |
| the gateway's routes around a search | `web/runtime/frontend.mjs`, on the dispatcher of [tab_search.md](tab_search.md) |
| RDKit 2026.3.6 inside the gateway's process | the same release under Emscripten, as a third module (`nix/chem/gateway.cpp`, 2.6 MB) |
| Keycloak and the user database | one guest; the token is a label |
| MongoDB's `results` collection | a `results` table in the state file, holding no result: each row names the recording that replays to it |

## What was changed in upstream's frontend

Four things, and one component.

- **`one-fetch.patch`**, five lines of `src/common/api.js`. The client's two
  `fetch` calls become `(globalThis.amnesicFetch || fetch)`. With nothing
  installed, the frontend is upstream's.
- **`worker.patch`**, three lines of `vite.config.js`. The frontend already
  registers a service worker; it now also loads `amnesic-sw.js`, and does
  not answer `/api/` or the runtime's files with its offline page.
- **`footer.patch`**, the one component changed (`Footer.vue`), decided
  2026-12-06 as the single exception to the askcos view being upstream's
  own. As shipped, the footer said "Created using FastAPI and Vue", linked
  MIT's privacy statement and named whatever git checkout `vite` ran in.
  None of that is true of this page. It now names ASKCOS's release label
  (`VITE_VERSION` from the pinned `askcos2_core/.env.example`), the
  `askcos2_core` pin the components are compared against, this repository's
  revision (`-dirty` when built from uncommitted work), the framework, and
  this page's own privacy statement (`web/shell/privacy.html`).
- **Three `<script>` tags in `index.html`**, ahead of the frontend's own:
  `amnesic-build.js`, `amnesic-defaults.js` and `amnesic-boot.js`. The
  last two are in `web/frontend/`. The first is written by the site build
  from the flake's pins, so that a new commit here does not rebuild the
  frontend.

Why a service worker: the frontend shows every structure as an `<img>` whose
address is `/api/draw/?smiles=...`. The browser loads those itself and no
script is asked, so the patched `fetch` never sees them. The worker hands
each to the page that asked, where the same dispatcher answers. It keeps
nothing.

## What a visitor is given that upstream's would not be

- **A login.** The frontend will not open the planner without a token. The
  boot script stores one, and upstream's "you are a guest" notice follows.
- **Saved settings**, if there are none (`web/frontend/defaults.js`). The
  frontend's compiled defaults are the `reaxys` template set, a search
  bounded by thirty seconds of wall clock, and reacting atoms on every
  one-step expansion. This build has one template set, bounds a search by
  iterations so that it can be replayed, and has no atom mapper. It refuses
  all three by name, and a first click that is refused is a poor
  introduction. So the settings a visitor starts from are upstream's with
  `bkms_metabolic`, `max_iterations: 30` and `return_reacting_atoms: false`.
  The 30 is this project's number; upstream has none. Since 2026-12-12
  there is an atom mapper, a module a visitor chooses
  ([atom_map_rxnmapper.md](atom_map_rxnmapper.md)): where it was chosen
  the settings start with `return_reacting_atoms: true`, as upstream's do.

## The routes, and how each stands to upstream's

"As upstream" means written from upstream's code to give the same answer.
[routes.md](routes.md) then asked upstream's gateway and these the same
things; the asynchronous paths are the ones it could not ask.

| Route | Upstream's | Standing |
|---|---|---|
| `POST /api/tree-search/controller/call-async` | `TreeSearchController.call_async` and the backend's `call_sync` | as upstream: a result is filed pending, marked started, completed or failed; the answer carries the result's id. Options this build does not implement are refused before a result is filed |
| `GET /api/legacy/celery/task/<id>/` | `V1CeleryTaskAdapter` | as upstream, field for field ([tab_search.md](tab_search.md)) |
| `GET /api/results/list`, `retrieve`, `DELETE destroy` | `TreeSearchResultsController` | as upstream for a tree builder result, including `standardize_result_tb`: a molecular weight on every chemical and ten figures on every route. `list` is newest first; upstream sorts by a field nothing sets. `create`, `update`, `share`, `add`, `remove` are not here |
| `POST /api/tree-search/expand-one/call-async` | `ExpandOneWrapper` | the expansion of [live_expand_one.md](live_expand_one.md) in upstream's response shape. Less than upstream: each precursor's `source.template` is null. Asking for reacting atoms, template extraction, clustering or the selectivity check is refused |
| `POST /api/rdkit/validate`, `canonicalize` | `utils/rdkit.py` | as upstream, on the same RDKit release |
| `POST /api/scscore/batch/call-sync` | `SCScoreBatchWrapper` | the scorer of [scscore.md](scscore.md), one score a SMILES |
| `POST /api/buyables/lookup` | `Buyables.lookup` | as upstream: the lowest price of each molecule and its source, by canonical SMILES. A lookup narrowed to a source is refused |
| `GET /api/buyables/sources` | `Pricer.list_sources` | as upstream, from the catalogue |
| `POST /api/historian/lookup-smiles-list` | `Historian.lookup_smiles_list` | **not upstream's answer**: zero for every molecule. The reaction counts are not in this build; a search here is told the same zeroes |
| `GET /api/draw` | `utils/draw.py` | **not upstream's picture**: RDKit's drawer with upstream's options and canvas size, as SVG, which is also what upstream sends unless asked. No abbreviations, no splitting into fragments, no alignment to a reference, no highlighting, no annotation, no PNG. Upstream's order of trying a chemical, a reaction and a template is kept |
| `GET /api/template/sets` | `Template.sets` | this build's one set. Less than upstream: no attribute names, since attribute filters are refused |
| `GET /api/admin/get-backend-status` | `WrapperRegistry.get_backend_status` | the six modules this build answers for, all ready |
| `GET /api/frontend-config/get-all-config` | `FrontendConfig.get_all_config` | empty, so every optional feature of the frontend is off |
| `GET /api/user/get-current-user`, `am-i-superuser`, `GET /api/banlist/{chemicals,reactions}/get` | the user and banlist utils | the guest, who is not a superuser and bans nothing |
| anything else under `/api/` | | 501, `not in this build: METHOD path`, and the page keeps a list of what was asked for |

Three things about upstream were found while writing these, and are kept:

- **A search does not obey `return_reacting_atoms`.** Upstream's planners
  send `false` to `expand_one` whatever they were asked
  (`api/expand_one_api.py`), and the frontend asks for `true`. So a search
  here reads it and ignores it, as upstream's does; one step obeys it
  upstream, and here obeys it where the atom mapper was chosen and refuses
  it, naming the module, where it was not.
- **The gateway's default for Retro\* is the value network on**, where the
  module's own default is off. A request that does not say has asked for
  it. The port treated a missing value as off until this stage, which was
  wrong for a request through the gateway; it is refused now.
- **A saved result's route figures are recomputed when it is read.** The
  planner's `depth` and `precursor_cost` are overwritten by
  `standardize_result_tb`'s, and its cost treats a price of zero as no
  price.

## The claims

Run 74, x86_64, headless Chromium 158, the real buyables catalogue,
`bkms_metabolic`, target `CCOC(=O)CC(C)=O`, the seeded settings (1,000
templates, 30 iterations), commit `5ed9b41`. The driver (`nix/frontend/drive.js`) reaches the frontend through
what is on the screen: upstream's own `data-cy` handles and its router.

| | What it says | Result |
|---|---|---|
| One Step expands the target | the planner's button gets a list of precursors and draws them | ✅ 58 precursor sets, 7 structures drawn |
| the Tree Builder gets its search | the job finishes, the saved result is complete, and the Tree Explorer shows the trees the result holds, with structures | ✅ "Discovered 200 trees after exploring 2915 total chemicals and 3210 total reactions"; 4 structures drawn |
| what is not here says so | a path this build does not answer reaches the frontend's client as a 501 naming it | ✅ `not in this build: POST /api/forward/controller/call-async` |
| what was shown is what was saved | the page's state file replays, crates only, to the page's digest | ✅ 1 search and 30 expansions, digest `8dcac01e7bde` |

Run 73, the same at the commit before, refuted the second claim: the driver
looked for the Tree Explorer's structures for three seconds after its text
appeared, and on the VM they had not been asked for yet. The driver now
waits for the first. Everything else in run 73 was as in run 74, the digest
included.

On a laptop in Chrome itself, over the six-row fixture catalogue and ethyl
acetate: 32 precursor sets from One Step, 32 trees from the Tree Builder,
the same 501, and a state file that replays to the page's digest.

## The bound

There is no numeric one. The search and the expansion are the ones the
other pages bound, reached by another door, and the state file's digest is
compared exactly. What is new here is shapes, and a shape either lets the
frontend show its page or does not.

## What it cost

On the fermenter's VM (run 74), which is about 14 times slower per expansion
than an arm64 laptop:

- **One Step:** 7.1 s from the button to a finished expansion, at 1,000
  templates.
- **Build Tree:** 416 s from the button to a finished job, 30 iterations at
  1,000 templates. The frontend polled the task 413 times meanwhile.
- **Boot:** 15.4 s: DuckDB 7.0 s, the ONNX session 4.2 s, fetching the model
  2.8 s, the three chemistry modules 0.9 s between them.
- **The state file:** 7.1 MB for the one search. Replayed with the crates
  alone in 6.9 s.

On the laptop, over the fixture: One Step 0.4 s, Build Tree 14 s, a 3.5 MB
state file replayed in 0.26 s.

The site is upstream's frontend, 38 MB, beside the runtime's files.

## Why the check can fail

`nix/live/gateway_check.mjs` runs every route above under node over a
fixture catalogue: a template set the build does not hold is refused and no
result is filed; a result read before its search finishes is a 409; a
result deleted is a 404 and its recording is still there; one route's
figures are worked out a second way from the node dictionary and must
agree; text that is not a molecule is a 400 from the drawer and a 500 from
`canonicalize`; one step with reacting atoms is refused; a buyables lookup
leaves out what the catalogue does not hold.

`nix/chem/gateway_test.mjs` checks the gateway's chemistry at build time:
weights against arithmetic, a five-bonded carbon that reads and does not
sanitise, a drawing with every bond, a canvas that follows the molecule.

In the experiment, a search that finds no tree or a target with no
precursor leaves its claim undecided, and a Tree Explorer that shows a
different number of trees than the result holds refutes.

## What is not covered

- Agreement with upstream's gateway: see [routes.md](routes.md), which
  covers every route above but the asynchronous ones.
- Every page of the frontend but the planner and the results list: forward
  prediction, solubility, the drawing tool's conversions, buyables
  management, banlists, the status page, the admin pages. Their calls
  answer 501.
- In the planner: template details beside a step, reacting-atom
  highlighting, clustering, saving an Interactive Path Planner network as a
  result, sharing, the analyses in the Tree Explorer's side panel.
- A reload. The state is in the page's memory until stage 5 gives it a save
  and a load, so a full page load forgets every result. The driver moves
  between pages by the frontend's own router.
- The first visit's first seconds: until the service worker has taken
  control of the page, a structure requested by URL goes to the host and is
  not found. In the driver's run it had control before anything was drawn.
- A new build reaching a returning visitor: the frontend's service worker
  serves its cached files first, the two scripts above among them.
- Any browser but Chromium.

## How to re-run it

```
nix run ./verify# -- experiment run askcos verify/experiments/tree_builder_in_tab.py
nix run .#amnesic-site            # http://127.0.0.1:8096/#alone for the frontend with no shell, fixture catalogue
nix build .#checks.<system>.live-gateway-check
```

`nix run .#browser-site -- answers.json [catalogue.parquet] [target.txt]`
is the driver alone, on Linux.
