# The frontend's routes against upstream's gateway

**Headline: asked the same 50 things, upstream's gateway and the port gave
the same answer to 44 and differed on 6 only where this page says they do.
A saved result is standardised to the same figures, path for path. The
first run found eight differences nobody had documented: six were faults in
the port, since fixed, and three statements in
[frontend.md](frontend.md) about what upstream does were wrong.**

[frontend.md](frontend.md) lists the routes written so that upstream's
frontend could run with no server, and says of them that none was compared
with upstream. This page is that comparison.

## What replaces what

| Upstream | Here |
|---|---|
| the gateway (`askcos2_core`) on the fermenter's stack, over HTTP | `web/runtime/frontend.mjs` under node, behind the same dispatcher the tab uses (`nix run .#live-gateway-ask`) |
| Celery, for anything asked asynchronously | not there on the stack, so upstream is asked synchronously (see "What is not covered") |

## How two answers are compared

Both sides are asked each step of `verify/askcos_verify/routes.py`. The two
JSON answers are walked together and every path at which they differ is
listed. A step then says which paths it expected:

- **ignored**: different by construction, such as an id, a date, a user's
  name;
- **documented**: where the port is known to answer other than upstream.

Anything else is a difference. A documented difference that is *not* found
is reported too, which is how the three wrong statements below came to
light.

## The claims

Run 80, x86_64, commit `2e17d2a`, target `CCOC(=O)CC(C)=O`, the real
catalogue, `bkms_metabolic`.

| | What it says | Result |
|---|---|---|
| nothing differs that was not documented | no step has a difference outside what it ignores and what it documents | ✅ 44 the same, 6 different only as documented, 0 otherwise |
| what is documented as different is | no documented difference turned out to be the same | ✅ every one was found |
| a saved result is standardised as upstream's is | upstream's own search answer, saved there and read back, against the same answer through the port's `standardize` | ✅ no differing path: a molecular weight on every chemical and ten figures on every route, floats within 1e-9 |

## Route by route

| Route | Steps | Result |
|---|---|---|
| `rdkit/canonicalize`, `rdkit/validate` | 8 molecules, a reaction, three texts that are not molecules, one non-isomeric | the same; on bad input the error's text is ignored, since upstream's is its Python traceback |
| `scscore/batch/call-sync` | 8 molecules | the same within 1e-6, the scorer's own bound ([scscore.md](scscore.md)) |
| `buyables/lookup` | 8 molecules canonicalised, 2 as written | the same |
| `buyables/sources` | | the same |
| `historian/lookup-smiles-list` | 8 molecules | **documented**: the port answers zero; upstream's counts are real (ibuprofen 1 as reactant, ethanol 7 and 3) |
| `template/sets` | | **documented**: upstream names two attributes of the set (`ring_delta`, `chiral_delta`); the port names none |
| `admin/get-backend-status` | the six modules the port lists | the same but for **documented** `backend_url`; whether Retro\* is ready is ignored, since this stack was not started with it |
| `frontend-config/get-all-config` | | **documented**: upstream sends three settings; the port an empty list |
| `draw` | a molecule, a reaction, a template, a non-molecule | the same status and content type. The pictures are not compared and are known not to match |
| `tree-search/expand-one/call-sync` | the target, with the frontend's own options | the same 7 precursors in the same order, scores within 1e-4; **documented**: upstream puts the template's own record beside each, the port null |
| `results/list` | one result | the same, ids, dates and user ignored |
| `results/retrieve` | the envelope; the standardised result; an id nobody filed; a deleted one | the same |
| `results/destroy` | once, and again | the same |
| filing a result | | **documented**: two different routes, 201 from upstream's `create` and 200 from the port's controller |
| `user/get-current-user`, `am-i-superuser`, `banlist/*/get` | | the same, user name and login date ignored |
| `tooltip/*` (run 131) | the three texts upstream serves | the same |
| `context-recommender/v1/condition-uncleaned/call-sync` (run 131) | four reactions; by default; in camelCase with structures only and no scores; counts of -1, -5 and 0 | the same conditions, scores and temperatures within 1e-4 ([context_recommender.md](context_recommender.md)) |
| `context-recommender/v1/condition-cleaned/call-sync` (run 131) | with reagents empty, with reagents given, a count of -1 | the same |
| the same two, refused | no reagents on the cleaned route, a field the route does not have, no reaction: 422 on both sides. Three strings that are not reactions: 500 on both | the same status; upstream's words are a server's and are not compared |
| `forward/controller/call-sync`, `forward/call-sync`, `forward/wldn5/call-sync` (run 137) | three reactions; by default; with reagents and solvent; the other model in camelCase; two at once; the wrapper with one and with a list | the same products in the same order, scores and probabilities within 1e-3 ([forward_wldn5.md](forward_wldn5.md)) |
| the same, failed and refused | unreadable reactants, two atoms, nothing, a failure before an answer, contexts given: a body that says 500. No reactants, an unknown field, backend or model, an empty list: 422 or 500 on both sides | the same; upstream's message is a traceback and is not compared |
| a forward backend that is not ported | `graph2smiles` | **documented**: 501 here by name; 500 from upstream, whose stack did not start it |
| `fast-filter/call-sync` (run 137) | two reactions; a side that cannot be read; one side only; no reaction | the same score within 1e-5, the same failures |

**Since run 80 the list has grown to 103 steps.** Run 137, x86_64, commit
`5f60169`: 98 the same, 5 different only as documented, 0 otherwise, and all
three claims confirmed. The frontend's config is compared as answered since
run 135: what upstream answers there is what its database holds, which a
stack just started has none of. Before that, run 131 at `d94f53b`: 75
steps, 70 the same. The historian's five steps came with run 122
([step5.md](step5.md)); the tooltips' three and the conditions' twenty with
this one.

**What run 130 found on the way, and what was done.** With
`n_conditions: -1` upstream answered sixteen conditions and the port
seventeen. Upstream cuts its list to the count and then cuts what it hands
on to be scored again, so a negative count is taken from the end twice. The
port now does the same. And upstream's gateway closes a connection after
answering 500 without saying so: the comparison's own client reused one and
was reset (runs 127 and 129), and now opens a connection a request.

## What the first run found

Run 78 refuted the first two claims. Eight steps differed where nothing was
documented.

**Faults in the port, fixed:**

- `buyables/lookup` gave each molecule a `smiles` field. Upstream gives
  price and source.
- `results/list` left `result` and `settings` out. Upstream sends both as
  null.
- `rdkit/canonicalize` on bad input left `type` out of its error.
- `scscore/batch` sent a success message. Upstream's batch wrapper sends
  an empty one.
- `get-backend-status` had descriptions of the port's own wording.
- One step left out each contributor's `attributes` (upstream says the
  backend's options back), and five keys upstream writes as null. They are
  added on the route and not in what a search records, so no saved session
  or digest moved.

**Statements about upstream that were wrong, corrected in
[frontend.md](frontend.md):**

- that `buyables/lookup` answers less than upstream's (no `lead_time` or
  `properties`): upstream's lookup sends neither;
- that upstream draws PNG unless asked: it answers SVG, as the port does;
- that one step's `mapped_smiles` and reacting atoms are less than
  upstream's: unasked, upstream sends the same empty values.

**A fault in the comparison:** one step was asked of upstream without a
token and answered 401, so run 78 compared nothing there. Run 79 did, and
found the one-step fault above.

## The bound

Exact, but for three stated tolerances: 1e-6 on SCScore and 1e-4 on a
one-step expansion's scores, both the bounds of those modules' own pages,
and 1e-9 on a standardised result's figures, where the same sums are taken
in Python and in JavaScript.

## Why the check can fail

It did, twice. `verify/tests/test_routes.py` holds the rule to: every
differing path is found; a status is compared; a documented path does not
hide another beside it; a documented difference that is absent is reported.

## What is not covered

- **Upstream's asynchronous paths**: `controller/call-async`,
  `expand-one/call-async` and the task poll. The fermenter's stack runs no
  Celery. The port's own versions of these are checked under node and
  driven by the frontend, and are not compared with upstream.
- **The search inside a saved result.** Each side saved its own search;
  [live_search.md](live_search.md) compares searches. Here the port
  standardises upstream's search, so the figures are compared on one input.
- **`num_trees`** in the list: upstream's `create` does not count them, so
  the field is ignored.
- **The pictures** `draw` returns.
- One target, one result, one user. Refusals (422) are not compared: the
  port refuses options upstream accepts, by design.
- Retro\* through the controller.

## An observation about upstream

`GET /api/user/get-current-user` answers with the user's `hashed_password`
among its fields. The frontend has no use for it. Not filed.

## How to re-run it

```
nix run ./verify# -- experiment run askcos verify/experiments/gateway_routes_match.py
nix run .#live-gateway-ask -- <catalogue.parquet> <steps.jsonl> <out.jsonl>
```

The run takes about three minutes on a stack that is up. It registers one
user with a random name on upstream's stack and leaves it there.
