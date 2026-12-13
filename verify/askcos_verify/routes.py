"""The frontend's routes, asked of upstream's gateway and of the port.

`web/runtime/frontend.mjs` answers the paths upstream's frontend calls around
a search. They were written from upstream's code. This is what asks upstream's
gateway and the port the same things and says, path by path, where the two
answers differ.

A step is asked of both sides, usually in the same words. What comes back is
compared by one rule: walk the two JSON values together and list every path
at which they differ. A step then says which of those paths it expected:

- `ignore`: paths that differ by construction and say nothing (an id, a
  date, a user name).
- `known`: paths at which the port is documented to answer less than, or
  other than, upstream. A difference here is reported as known, and a step
  whose `known` paths turn out *not* to differ says so too: a documented
  difference that has gone away is a document to correct.

Anything else that differs is a difference.

Upstream's asynchronous paths need Celery, which the fermenter's stack does
not run. So upstream is asked synchronously, and a saved result is made there
by `results/create` from upstream's own search answer; `results/retrieve`
then standardises it as it would one a worker had saved.
"""

from __future__ import annotations

import fnmatch
import json
import math
import secrets
import time
from pathlib import Path
from typing import Any

import httpx

from askcos_verify import crossed, endtoend, fuzz

#: Molecules the plain routes are asked about: the search corpus's kind, one
#: with stereo, one the catalogue does not hold, and three that are not
#: molecules in three different ways.
MOLECULES = (
    "CCO",
    "OCC",
    "CC(=O)Oc1ccccc1C(=O)O",
    "CC(C)Cc1ccc(cc1)[C@@H](C)C(=O)O",
    "N[C@@H](Cc1ccccc1)C(=O)O",
    "CCOC(=O)CC(C)=O",
    "c1ccc2ccccc2c1",
    "C1CCCCC1C(F)(F)C(Br)CN",
)
NOT_MOLECULES = ("C((", "", "c1ccccc")
REACTION = "CC(=O)O.OCC>>CCOC(C)=O"
#: Reactions conditions are asked for: a Suzuki coupling, an amide from an
#: acid chloride, an esterification with its atoms mapped and an agent
#: written in, and a reduction that makes a stereocentre.
CONDITIONS = (
    "OB(O)c1ccccc1.Brc1ccc(C)cc1>>Cc1ccc(-c2ccccc2)cc1",
    "CC(=O)Cl.Nc1ccc(O)cc1>>CC(=O)Nc1ccc(O)cc1",
    "[CH3:1][C:2](=[O:3])[OH:4].[OH:5][CH2:6][CH3:7]>OS(=O)(=O)O>[CH3:7][CH2:6][O:5][C:2]([CH3:1])=[O:3]",
    "CC(=O)C(=O)O>>C[C@H](O)C(=O)O",
)

#: Reactants a product is asked of: a Suzuki coupling, an amide from an acid
#: chloride, and an SNAr. None has a symmetry that ties two of its products,
#: which the two sides would be free to rank either way.
FORWARD = (
    "OB(O)c1ccccc1.Brc1ccc(C)cc1",
    "CC(=O)Cl.Nc1ccc(O)cc1",
    "Fc1ccc([N+](=O)[O-])cc1.C1COCCN1",
)

Step = dict[str, Any]


def _same(name: str, method: str, url: str, body: Any = None, **rest: Any) -> Step:
    request = {"method": method, "url": url, "body": body}
    return {"name": name, "upstream": request, "port": request, **rest}


def steps(target: str, model: str, budget: int, raw: Path, result_id: str, user: str) -> list[Step]:
    """Every step, in the order asked. `raw` is where upstream's own search
    answer is kept between the step that makes it and the steps that use it."""
    out: list[Step] = []
    for index, smiles in enumerate((*MOLECULES, REACTION, *NOT_MOLECULES)):
        out.append(_same(f"canonicalize {index}", "POST", "/api/rdkit/canonicalize", {"smiles": smiles},
                         ignore={"error": "upstream's text carries its traceback, with the paths of its files"}))
        out.append(_same(f"validate {index}", "POST", "/api/rdkit/validate", {"smiles": smiles}))
    out.append(
        _same("canonicalize, not isomeric", "POST", "/api/rdkit/canonicalize",
              {"smiles": MOLECULES[3], "isomericSmiles": False})
    )
    # The scorer's bound is its own page's (`docs/equivalence/scscore.md`).
    out.append(_same("scscore", "POST", "/api/scscore/batch/call-sync", {"smiles": list(MOLECULES)}, tolerance=1e-6))
    out.append(_same("buyables lookup", "POST", "/api/buyables/lookup", {"smiles": list(MOLECULES)}))
    out.append(_same("buyables lookup, as written", "POST", "/api/buyables/lookup",
                     {"smiles": ["OCC", "CCO"], "canonicalize": False}))
    out.append(_same("buyables sources", "GET", "/api/buyables/sources"))
    # The counts are BKMS's on both sides: what the stack is seeded with, and
    # what the port's node runtime is given. Upstream's rows name the corpus
    # `bkms`; the frontend asks by the template set's name.
    out.append(_same("historian", "POST", "/api/historian/lookup-smiles-list", {"smiles_list": list(MOLECULES)}))
    out.append(_same("historian, by corpus", "POST", "/api/historian/lookup-smiles-list",
                     {"smiles_list": list(MOLECULES), "template_sets": ["bkms"]}))
    out.append(_same("historian, as the frontend asks", "POST", "/api/historian/lookup-smiles-list",
                     {"smiles_list": list(MOLECULES), "template_sets": ["bkms_metabolic"]}))
    # Upstream binds the method to the route as written, so the booleans are
    # read from the query and one in the body is not read (run 113).
    out.append(_same("historian, canonicalize in the body", "POST", "/api/historian/lookup-smiles-list",
                     {"smiles_list": ["OCC", "CCO"], "canonicalize": False}))
    out.append(_same("historian, as written", "POST", "/api/historian/lookup-smiles-list?canonicalize=false",
                     {"smiles_list": ["OCC", "CCO"]}))
    out.append(_same("template sets", "GET", "/api/template/sets/", prepare="sets_upstream_seeded",
                     known={"attributes.*": "attribute filters are refused, so none is named"}))
    out.append(_same("backend status", "GET", "/api/admin/get-backend-status", prepare="modules_the_port_lists",
                     ignore={"modules.tree_search_retro_star.ready": "whether this stack was started with Retro*"},
                     known={"modules.*.backend_url": "there is no backend to name"}))
    # Upstream answers what a deployment's database holds, which a stack
    # just started has none of and one that a frontend has visited has: the
    # port answers an empty list, so every optional feature is off. That it
    # answered, and as what, is what is compared (run 135).
    out.append(_same("frontend config", "GET", "/api/frontend-config/get-all-config", lens="answered"))
    for category in ("context/context-overview", "forward/forward-overview", "solubility/solubility-overview"):
        out.append(_same(f"tooltip {category}", "GET", f"/api/tooltip/{category}"))
    for index, smiles in enumerate((MOLECULES[2], REACTION, "[C:1][OH:2]>>[C:1][O:2]C", "C((")):
        out.append(_same(f"draw {index}", "GET", f"/api/draw/?smiles={_quote(smiles)}", lens="answered"))

    # The condition recommender's v1 routes, the first of which is what the
    # frontend's Condition Recommendation tab asks (asynchronously there).
    # Probabilities and temperatures are f32 sums taken in another order, so
    # they are held to a tolerance; the conditions named are not.
    uncleaned = "/api/context-recommender/v1/condition-uncleaned/call-sync"
    cleaned = "/api/context-recommender/v1/condition-cleaned/call-sync"
    for index, reaction in enumerate(CONDITIONS):
        out.append(_same(f"conditions {index}", "POST", uncleaned,
                         {"smiles": reaction, "n_conditions": 10, "with_smiles": False, "return_scores": True},
                         tolerance=1e-4))
    out.append(_same("conditions, by default", "POST", uncleaned, {"smiles": CONDITIONS[0]}, tolerance=1e-4))
    out.append(_same("conditions, in camelCase, structures only, no scores", "POST", uncleaned,
                     {"smiles": CONDITIONS[1], "nConditions": 3, "withSmiles": True, "returnScores": False},
                     tolerance=1e-4))
    # A negative count is a slice from the end, which upstream takes of the
    # conditions twice and of the scores once (run 130).
    out.append(_same("conditions, all but the last", "POST", uncleaned,
                     {"smiles": CONDITIONS[0], "n_conditions": -1}, tolerance=1e-4))
    out.append(_same("conditions, all but the last five", "POST", uncleaned,
                     {"smiles": CONDITIONS[1], "n_conditions": -5}, tolerance=1e-4))
    out.append(_same("conditions, cleaned, all but the last", "POST", cleaned,
                     {"smiles": CONDITIONS[0], "reagents": [], "n_conditions": -1}, tolerance=1e-4))
    out.append(_same("conditions, none", "POST", uncleaned, {"smiles": CONDITIONS[0], "n_conditions": 0}))
    out.append(_same("conditions, cleaned", "POST", cleaned,
                     {"smiles": CONDITIONS[0], "reagents": [], "n_conditions": 5}, tolerance=1e-4))
    out.append(_same("conditions, cleaned, reagents given and not read", "POST", cleaned,
                     {"smiles": CONDITIONS[0], "reagents": ["CCO"], "n_conditions": 5}, tolerance=1e-4))
    # Refused by the gateway's own validation, 422 on both sides. Upstream's
    # body is pydantic's list of errors and the request back; the port's is
    # a sentence. That it was refused, and as what, is what is compared.
    out.append(_same("conditions, cleaned, with no reagents said", "POST", cleaned, {"smiles": CONDITIONS[0]}, lens="status"))
    out.append(_same("conditions, with a field nobody reads", "POST", uncleaned,
                     {"smiles": CONDITIONS[0], "reagents": []}, lens="status"))
    out.append(_same("conditions, with no reaction", "POST", uncleaned, {"n_conditions": 3}, lens="status"))
    # What the module's route raises on, which its gateway answers 500 for.
    for index, smiles in enumerate(("CCO", "C((.OCC>>CCOC(C)=O", "CC(=O)O.OCC>>c1ccccc")):
        out.append(_same(f"conditions, not a reaction {index}", "POST", uncleaned, {"smiles": smiles}, lens="status"))

    # The forward predictor, through the controller the frontend's Product
    # Prediction tab asks (asynchronously there), its other prefix, and the
    # WLDN5 wrapper under it. Scores and probabilities are f32 sums taken in
    # another order; the products named, and their order, are not.
    controller = "/api/forward/controller/call-sync"
    wldn5 = "/api/forward/wldn5/call-sync"
    words = {"message": "upstream's text carries its traceback"}
    for index, reactants in enumerate(FORWARD):
        out.append(_same(f"forward {index}", "POST", controller,
                         {"smiles": [reactants], "backend": "wldn5", "model_name": "pistachio"}, tolerance=1e-3))
    out.append(_same("forward, by default", "POST", controller, {"smiles": [FORWARD[1]]}, tolerance=1e-3))
    out.append(_same("forward, with conditions, as the frontend asks", "POST", controller,
                     {"smiles": [FORWARD[0]], "backend": "wldn5", "model_name": "pistachio",
                      "reagents": "O=C([O-])[O-].[K+].[K+]", "solvent": "CCO.O"}, tolerance=1e-3))
    out.append(_same("forward, the other model, in camelCase", "POST", controller,
                     {"smiles": [FORWARD[2]], "modelName": "uspto_500k"}, tolerance=1e-3))
    out.append(_same("forward, two at once", "POST", controller, {"smiles": [FORWARD[1], FORWARD[2]]}, tolerance=1e-3))
    out.append(_same("forward, the controller's other prefix", "POST", "/api/forward/call-sync",
                     {"smiles": [FORWARD[1]]}, tolerance=1e-3))
    out.append(_same("forward, the wrapper", "POST", wldn5, {"reactants": FORWARD[1]}, tolerance=1e-3))
    out.append(_same("forward, the wrapper, a list and the other model", "POST", wldn5,
                     {"reactants": [FORWARD[1], FORWARD[2]], "model_name": "uspto_500k"}, tolerance=1e-3))
    # What the service fails on, which its wrapper answers as a body that
    # says 500 under a status that says 200: molecules that cannot be read,
    # and fewer than four atoms.
    for index, reactants in enumerate(("C((.OCC", "CO", "")):
        out.append(_same(f"forward, not reactants {index}", "POST", controller, {"smiles": [reactants]}, ignore=words))
    out.append(_same("forward, the wrapper, not reactants", "POST", wldn5, {"reactants": "c1ccccc.CCO"}, ignore=words))
    # The last answer's status is the request's: one failure before an
    # answer is an answer with a list missing.
    out.append(_same("forward, a failure and then an answer", "POST", controller,
                     {"smiles": ["CO", FORWARD[1]]}, tolerance=1e-3))
    out.append(_same("forward, the wrapper, contexts given", "POST", wldn5,
                     {"reactants": FORWARD[1], "contexts": ["CCO"]}, ignore=words))
    # Refused by the gateway's validation, or failed inside the controller.
    out.append(_same("forward, with no reactants said", "POST", controller, {"backend": "wldn5"}, lens="status"))
    out.append(_same("forward, with a field nobody reads", "POST", controller,
                     {"smiles": [FORWARD[1]], "contexts": []}, lens="status"))
    out.append(_same("forward, a backend there is none of", "POST", controller,
                     {"smiles": [FORWARD[1]], "backend": "wln"}, lens="status"))
    out.append(_same("forward, a model there is none of", "POST", controller,
                     {"smiles": [FORWARD[1]], "model_name": "reaxys"}, lens="status"))
    out.append(_same("forward, the wrapper, a model there is none of", "POST", wldn5,
                     {"reactants": FORWARD[1], "model_name": "reaxys"}, lens="status"))
    out.append(_same("forward, no reactants in the list", "POST", controller, {"smiles": []}, lens="status"))
    out.append(_same("forward, a backend that is not in this build", "POST", controller,
                     {"smiles": [FORWARD[1]], "backend": "graph2smiles"}, lens="status",
                     known={"status": "upstream fails on a backend its stack did not start, 500; the port refuses "
                                      "one it has not ported, 501"}))

    # The fast filter's own route, which is what "Get reaction score" asks.
    filtered = "/api/fast-filter/call-sync"
    for index, reaction in enumerate(CONDITIONS[:2]):
        reactants, _, product = reaction.partition(">>")
        out.append(_same(f"fast filter {index}", "POST", filtered, {"smiles": [reactants, product]}, tolerance=1e-5))
    out.append(_same("fast filter, a side that cannot be read", "POST", filtered, {"smiles": ["C((", "CCO"]}, tolerance=1e-5))
    out.append(_same("fast filter, one side only", "POST", filtered, {"smiles": ["CCO"]}, ignore=words))
    out.append(_same("fast filter, with no reaction", "POST", filtered, {}, lens="status"))

    one_step = {
        "smiles": target,
        "retro_backend_options": [
            {"retro_backend": "template_relevance", "retro_model_name": model, "max_num_templates": 1000,
             "max_cum_prob": 0.999, "attribute_filter": [], "threshold": 0.3, "top_k": 10}
        ],
        "banned_chemicals": [],
        "banned_reactions": [],
        "use_fast_filter": True,
        "fast_filter_threshold": 0.75,
        "retro_rerank_backend": "relevance_heuristic",
        "cluster_precursors": False,
        "extract_template": False,
        "return_reacting_atoms": False,
        "selectivity_check": False,
    }
    out.append({"name": "one step",
                "upstream": {"method": "POST", "url": "/api/tree-search/expand-one/call-sync", "body": one_step,
                             "token": True},
                "port": {"method": "POST", "url": "/api/tree-search/expand-one/call-sync", "body": one_step},
                "tolerance": 1e-4,
                "known": {"result.*.model_metadata.*.source.template":
                          "the template's own record is not beside a precursor"}})
    # The same step asked as upstream's frontend asks it: every precursor
    # atom-mapped against the target by `atom_map_rxnmapper`, and the
    # target's atoms that change said beside it. Not yet run on a fermenter.
    with_atoms = {**one_step, "return_reacting_atoms": True, "atom_map_backend": "rxnmapper"}
    out.append({"name": "one step, with reacting atoms",
                "upstream": {"method": "POST", "url": "/api/tree-search/expand-one/call-sync", "body": with_atoms,
                             "token": True},
                "port": {"method": "POST", "url": "/api/tree-search/expand-one/call-sync", "body": with_atoms},
                "tolerance": 1e-4,
                "known": {"result.*.model_metadata.*.source.template":
                          "the template's own record is not beside a precursor"}})

    # The atom mapper's own routes: the controller's mapped reactions, and
    # the wrapper's with their confidence.
    mapper = "/api/atom-map/controller/call-sync"
    wrapper = "/api/atom-map/rxnmapper/call-sync"
    out.append(_same("atom map, the controller", "POST", mapper, {"smiles": [REACTION, FORWARD[1] + ">>CC(=O)Nc1ccc(O)cc1"]}))
    out.append(_same("atom map, the controller's other prefix", "POST", "/api/atom-map/call-sync", {"smiles": [REACTION]}))
    out.append(_same("atom map, the wrapper", "POST", wrapper, {"smiles": [REACTION]}, tolerance=1e-4))
    out.append(_same("atom map, one that cannot be mapped among those that can", "POST", mapper,
                     {"smiles": ["C((>>CC", REACTION]}))
    out.append(_same("atom map, the wrapper, nothing that can be mapped", "POST", wrapper, {"smiles": ["C((>>CC"]},
                     ignore=words))
    out.append(_same("atom map, nothing that can be mapped", "POST", mapper, {"smiles": ["C((>>CC"]}, lens="status"))
    out.append(_same("atom map, with no reactions said", "POST", mapper, {}, lens="status"))
    out.append(_same("atom map, a backend there is none of", "POST", mapper,
                     {"smiles": [REACTION], "backend": "other"}, lens="status"))
    out.append(_same("atom map, a backend that is not in this build", "POST", mapper,
                     {"smiles": [REACTION], "backend": "indigo"}, lens="status",
                     known={"status": "upstream fails on a backend its stack did not start, 500; the port refuses "
                                      "one it has not ported, 501"}))

    planner = crossed.default_options(fuzz.PLANNERS["mcts"])
    search = {
        **endtoend.gateway_request(target, model, planner["build_tree"], planner["enumerate_paths"], budget),
        "backend": "mcts",
        "description": "routes",
        "tags": "a, b;c",
    }
    out.append({"name": "upstream's own search", "upstream": {
        "method": "POST", "url": "/api/tree-search/controller/call-sync-without-token", "body": search,
        "keep": str(raw)}, "port": None})
    # The same saved result on both sides: upstream's is made from its own
    # search by `create`; the port's is filed by its controller.
    out.append({
        "name": "a result is filed",
        "upstream": {"method": "POST", "url": "/api/results/create", "token": True, "body": {
            "user": user, "description": "routes", "result_id": result_id, "result": {"$raw": str(raw)},
            "settings": {k: v for k, v in search.items() if "option" in k}, "tags": ["a", "b", "c"],
            "result_state": "completed", "result_type": "tree_builder", "target_smiles": target,
            "shared_with": [user]}},
        "port": {"method": "POST", "url": "/api/tree-search/controller/call-async", "body": search},
        "lens": "answered",
        "known": {"status": "upstream's `create` answers 201 and the port's controller 200: two different routes"},
    })
    listed_ignore = {"*.result_id": "an id", "*.created": "a date", "*.modified": "a date", "*.user": "a user",
                     "*.shared_with.*": "a user", "*.num_trees": "upstream's `create` does not count them",
                     "*._id": "Mongo's id"}
    out.append({
        "name": "results list",
        "upstream": {"method": "GET", "url": "/api/results/list", "token": True, "select": {"result_id": result_id}},
        "port": {"method": "GET", "url": "/api/results/list"},
        "ignore": listed_ignore,
    })
    out.append({
        "name": "result envelope",
        "upstream": {"method": "GET", "url": f"/api/results/retrieve?result_id={result_id}", "token": True},
        "port": {"method": "GET", "url": "/api/results/retrieve?result_id=$result"},
        "ignore": {**{k.removeprefix("*."): v for k, v in listed_ignore.items()},
                   "result": "two searches; the standardised result is compared in the next step",
                   "result.*": "the same"},
    })
    out.append({
        "name": "standardised result",
        "upstream": {"method": "GET", "url": f"/api/results/retrieve?result_id={result_id}", "token": True,
                     "pick": "result"},
        "port": {"standardize": str(raw)},
        "tolerance": 1e-9,
        "ignore": {"result_id": "an id"},
    })
    missing = "00000000-0000-0000-0000-000000000000"
    out.append({
        "name": "a result nobody filed",
        "upstream": {"method": "GET", "url": f"/api/results/retrieve?result_id={missing}", "token": True},
        "port": {"method": "GET", "url": f"/api/results/retrieve?result_id={missing}"},
        "ignore": {"detail": "the id is in the sentence"},
    })
    out.append({
        "name": "result deleted",
        "upstream": {"method": "DELETE", "url": f"/api/results/destroy?result_id={result_id}", "token": True},
        "port": {"method": "DELETE", "url": "/api/results/destroy?result_id=$result"},
        "ignore": {"message": "the id is in the sentence"},
    })
    out.append({
        "name": "result deleted twice",
        "upstream": {"method": "DELETE", "url": f"/api/results/destroy?result_id={result_id}", "token": True},
        "port": {"method": "DELETE", "url": "/api/results/destroy?result_id=$result"},
        "ignore": {"message": "the id is in the sentence", "detail": "the id is in the sentence"},
    })
    out.append({
        "name": "the deleted result, read",
        "upstream": {"method": "GET", "url": f"/api/results/retrieve?result_id={result_id}", "token": True},
        "port": {"method": "GET", "url": "/api/results/retrieve?result_id=$result"},
        "ignore": {"detail": "the id is in the sentence"},
    })
    for name, url in (
        ("current user", "/api/user/get-current-user"),
        ("superuser", "/api/user/am-i-superuser"),
        ("banned chemicals", "/api/banlist/chemicals/get"),
        ("banned reactions", "/api/banlist/reactions/get"),
    ):
        out.append({
            "name": name,
            "upstream": {"method": "GET", "url": url, "token": True},
            "port": {"method": "GET", "url": url},
            "ignore": {"username": "a user", "last_login": "a date", "hashed_password": "upstream's alone"}
            if name == "current user" else {},
        })
    return out


def _quote(text: str) -> str:
    from urllib.parse import quote

    return quote(text, safe="")


# -- asking upstream ----------------------------------------------------------


def account(base: str) -> tuple[str, str]:
    """A user of this run's own on upstream's stack, and a token for it.

    Upstream's result routes are per user. The name is random and the
    password is never written anywhere; the account is left behind, in a
    database that holds nothing else of anyone's.
    """
    user = f"amnesic_{secrets.token_hex(4)}"
    password = secrets.token_urlsafe(24)
    made = httpx.post(f"{base}/api/user/register", params={"username": user, "password": password}, timeout=60)
    if made.status_code >= 400:
        raise RuntimeError(f"upstream would not register a user: {made.status_code} {made.text[:300]}")
    token = httpx.post(f"{base}/api/admin/token", data={"username": user, "password": password}, timeout=60)
    if token.status_code >= 400:
        raise RuntimeError(f"upstream gave the new user no token: {token.status_code} {token.text[:300]}")
    return user, token.json()["access_token"]


def _filled(body: Any) -> Any:
    """A body with every `{"$raw": path}` replaced by that file's JSON."""
    if isinstance(body, dict):
        if set(body) == {"$raw"}:
            return json.loads(Path(body["$raw"]).read_text())
        return {key: _filled(value) for key, value in body.items()}
    if isinstance(body, list):
        return [_filled(one) for one in body]
    return body


def ask_upstream(base: str, asked: list[Step], token: str, timeout: float = 6 * 3600) -> list[dict[str, Any]]:
    """Each step's answer from upstream's gateway: `{name, status, type, body}`."""
    out = []
    # A connection a request: upstream's gateway closes one after a 500 and
    # does not say so, and the next request on it is reset (runs 127, 129).
    with httpx.Client(base_url=base, timeout=timeout, limits=httpx.Limits(max_keepalive_connections=0)) as client:
        for step in asked:
            request = step["upstream"]
            if request is None:
                continue
            headers = {"Authorization": f"Bearer {token}"} if request.get("token") else {}
            body = _filled(request.get("body"))
            try:
                answer = client.request(
                    request["method"], request["url"], json=body if body is not None else None, headers=headers
                )
            except httpx.TransportError as e:
                # The gateway dropped the connection, or went away. Which
                # step that was is the finding, so it is kept as an answer
                # like the port's own failures are, and the rest are asked
                # once the gateway answers again.
                if request.get("keep"):
                    raise
                out.append({"name": step["name"], "status": 0, "type": "",
                            "body": {"thrown": f"{type(e).__name__}: {e}"}})
                _until_answering(client)
                continue
            kind = answer.headers.get("content-type", "").split(";")[0]
            try:
                said: Any = answer.json() if kind == "application/json" else answer.text[:200]
            except json.JSONDecodeError:
                said = answer.text[:200]
            if request.get("keep"):
                if answer.status_code != 200 or not (said.get("result") or {}).get("uds"):
                    raise RuntimeError(f"upstream's search gave no tree: {answer.status_code} {str(said)[:300]}")
                Path(request["keep"]).write_text(json.dumps(said["result"]))
                said = {"kept": request["keep"], "stats": said["result"].get("stats")}
            if request.get("select") and isinstance(said, list):
                wanted = request["select"]
                said = [one for one in said if all(one.get(k) == v for k, v in wanted.items())]
            if request.get("pick") and isinstance(said, dict):
                said = said.get(request["pick"])
            out.append({"name": step["name"], "status": answer.status_code, "type": kind, "body": said})
    return out


def _until_answering(client: httpx.Client, seconds: float = 300.0) -> None:
    """Wait for upstream's gateway to answer anything again."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            client.get("/api/buyables/sources", timeout=10)
            return
        except httpx.TransportError:
            time.sleep(2)
    raise RuntimeError(f"upstream's gateway did not answer again within {seconds:.0f} s")


def port_steps(asked: list[Step]) -> list[dict[str, Any]]:
    """The steps as `nix/live/ask.mjs` reads them."""
    return [{"name": step["name"], **step["port"]} for step in asked if step["port"] is not None]


# -- comparing ----------------------------------------------------------------


def differences(a: Any, b: Any, tolerance: float = 0.0, path: str = "") -> list[tuple[str, str]]:
    """Every path at which two JSON values differ, with what each side has.

    Two numbers are the same within `tolerance`, relative to the larger and
    never tighter than absolute. A key or an index one side lacks is a
    difference at that key or index.
    """
    def at(key: object) -> str:
        return f"{path}.{key}" if path else str(key)

    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for key in sorted(set(a) | set(b)):
            if key not in a:
                out.append((at(key), f"upstream has none, the port {_brief(b[key])}"))
            elif key not in b:
                out.append((at(key), f"upstream {_brief(a[key])}, the port has none"))
            else:
                out += differences(a[key], b[key], tolerance, at(key))
        return out
    if isinstance(a, list) and isinstance(b, list):
        out = []
        if len(a) != len(b):
            out.append((at("length"), f"upstream {len(a)}, the port {len(b)}"))
        for index, (one, other) in enumerate(zip(a, b, strict=False)):
            out += differences(one, other, tolerance, at(index))
        return out
    number = (int, float)
    if isinstance(a, number) and isinstance(b, number) and not isinstance(a, bool) and not isinstance(b, bool):
        if a == b or math.isclose(a, b, rel_tol=tolerance, abs_tol=tolerance):
            return []
        return [(path, f"upstream {a!r}, the port {b!r}")]
    if type(a) is type(b) and a == b:
        return []
    return [(path, f"upstream {_brief(a)}, the port {_brief(b)}")]


def _brief(value: Any) -> str:
    text = json.dumps(value, sort_keys=True)
    return text if len(text) <= 90 else text[:87] + "..."


def _matches(path: str, patterns: dict[str, str]) -> str | None:
    for pattern in patterns:
        if pattern == "" or fnmatch.fnmatchcase(path, pattern) or fnmatch.fnmatchcase(path, pattern + ".*"):
            return pattern
    return None


def _prepared(step: Step, up: Any, port: Any) -> tuple[Any, Any]:
    if step.get("prepare") == "modules_the_port_lists":
        # Upstream lists every module it knows of; the port lists what it
        # answers for. Compared: those, by name.
        names = {one["name"] for one in port.get("modules", [])}
        by_name = {one["name"]: one for one in up.get("modules", []) if one["name"] in names}
        return ({"modules": by_name}, {"modules": {one["name"]: one for one in port.get("modules", [])}})
    if step.get("prepare") == "sets_upstream_seeded":
        # Upstream lists the sets whose templates are in its Mongo, and this
        # stack's is seeded with fewer than its model server holds; the port
        # lists every set it holds, each with its templates. Compared: the
        # sets upstream lists, which the port has to list too.
        seeded = up.get("template_sets", [])
        return up, {
            **port,
            "template_sets": [name for name in port.get("template_sets", []) if name in seeded],
            "attributes": {name: value for name, value in port.get("attributes", {}).items() if name in seeded},
        }
    return up, port


def compare(step: Step, up: dict[str, Any], port: dict[str, Any]) -> dict[str, Any]:
    """One step's verdict: `same`, `known` or `differs`, and why."""
    ignore: dict[str, str] = step.get("ignore", {})
    known: dict[str, str] = step.get("known", {})
    if step.get("lens") == "answered":
        # Whether it answered and as what; the body is not compared.
        found = differences({"status": up["status"], "type": up["type"]}, {"status": port["status"], "type": port["type"]})
    elif step.get("lens") == "status":
        # Whether it failed, and as which kind of failure: upstream's words
        # for one are a server's, and are not the port's.
        found = differences({"status": up["status"]}, {"status": port["status"]})
    else:
        a, b = _prepared(step, up["body"], port["body"])
        found = differences({"status": up["status"]}, {"status": port["status"]})
        found += differences(a, b, step.get("tolerance", 0.0))
    unexpected, expected, used = [], [], set()
    for path, what in found:
        if _matches(path, ignore) is not None:
            continue
        pattern = _matches(path, known)
        if pattern is None:
            unexpected.append((path, what))
        else:
            expected.append((path, what))
            used.add(pattern)
    gone = sorted(set(known) - used)
    verdict = "differs" if unexpected else "known" if expected else "same"
    return {
        "name": step["name"],
        "verdict": verdict,
        "upstream_status": up["status"],
        "port_status": port["status"],
        "differs": [{"path": path, "what": what} for path, what in unexpected[:12]],
        "differs_count": len(unexpected),
        "known": sorted({known[_matches(path, known) or ""] for path, _ in expected}),
        "known_count": len(expected),
        # Documented as different, and found the same.
        "known_but_same": [{"path": pattern, "documented": known[pattern]} for pattern in gone],
    }


def compare_all(asked: list[Step], upstream: list[dict[str, Any]], port: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ups = {one["name"]: one for one in upstream}
    ports = {one["name"]: one for one in port}
    return [
        compare(step, ups[step["name"]], ports[step["name"]])
        for step in asked
        if step["upstream"] is not None and step["port"] is not None
    ]
