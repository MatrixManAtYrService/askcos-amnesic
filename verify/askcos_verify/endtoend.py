"""The port's live search against upstream's whole stack, on the routes.

Every other comparison of the search holds something fixed. `fuzz` and
`crossed` give both planners the same expansions, so a difference is the
planner's; `live` compares one expansion at a time. Here nothing is shared:
upstream's MCTS asks upstream's gateway, which asks upstream's template
model, filter, scorer and Mongo; the port asks its own of each. It is the
question a user has — would the tab have shown me what the server shows? —
and it is the only place the ways two faithful expansions may differ are
added up:

- scores that differ by the models' rounding (2.4e-5 on a model score);
- precursors that tie exactly, in the order of whichever C++ library
  `rdchiral_cpp` was built with (docs/equivalence/live_expand_one.md);
- the template at the cumulative-probability cut;
- an upstream service that fails, which upstream reads as a dead end.

So this does not claim the two trees are equal, and a difference is not a
fault in either arm. It **measures**: at each budget, are the routes the same
set, and if not, how many are shared. The one thing claimed is that the
comparison could have seen a difference at all — a target whose search found
no route in either arm, or finished before its first budget, decides nothing.

Routes are compared as sets of reactions, each reaction as its SMILES. The two
arms canonicalise with different RDKit releases (2020.09.5 and 2021.03.5),
which `live` found to agree on every SMILES of the corpus; if they ever did
not, it would show here as routes only one arm has, which is the safe
direction to be wrong in.
"""

from __future__ import annotations

import dataclasses
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from askcos_verify import trees

# Seconds, for every clock of upstream's this module sets. What is compared is
# what upstream computes; how long it took on this machine is not.
NEVER = 10**9


class Failed(RuntimeError):
    """Upstream's stack did not answer a search with a tree."""


def gateway_request(
    target: str, model: str, build: dict[str, Any], enumerate_paths: dict[str, Any], budget: int
) -> dict[str, Any]:
    """Upstream's `MCTSInput` for the search `crossed.default_options` names.

    The expansion options are the ones the port's live search uses, spelled
    out rather than left to defaults: the gateway's own default model is
    `reaxys`, its default rerank is none, and a backend's default template
    count is 1000 where MCTS's is 100.
    """
    tree = {k: v for k, v in build.items() if k != "termination_logic"}
    if build.get("termination_logic") != {"and": ["buyable"]}:
        raise ValueError(f"only buyability is carried to the gateway, not {build.get('termination_logic')}")
    return {
        "smiles": target,
        "expand_one_options": {
            "template_max_count": 100,
            "template_max_cum_prob": 0.995,
            "retro_backend_options": [
                {
                    "retro_backend": "template_relevance",
                    "retro_model_name": model,
                    "max_num_templates": 100,
                    "max_cum_prob": 0.995,
                }
            ],
            "use_fast_filter": True,
            "filter_threshold": 0.75,
            "retro_rerank_backend": "relevance_heuristic",
            "cluster_precursors": False,
            "return_reacting_atoms": False,
        },
        "build_tree_options": {
            **tree,
            "max_iterations": budget,
            # The iteration count is the bound; upstream's wall clock is not
            # allowed to be one.
            "expansion_time": NEVER,
            "buyable_logic": "and",
        },
        "enumerate_paths_options": {
            **enumerate_paths,
            "path_format": "json",
            "json_format": "nodelink",
        },
    }


# What upstream's services print when a callee failed and they carried on with
# an empty answer in its place. Every caller in the stack does this
# (`api/*_api.py` in expand_one, mcts and retro_star), so a failed expansion
# reaches the search as a molecule with no precursors and the response says
# nothing. The logs are the only place it shows.
SWALLOWED = (
    "An error occurred",
    "Connection error for",
    "Read timed out",
    "500 Internal Server Error",
)
# Upstream's own services; Mongo and the supervisor repeat or say nothing.
QUIET_LOGS = ("mongo.log", "process-compose.log")


def log_marks(logs: Path) -> dict[str, int]:
    """Where each of upstream's logs ends now."""
    return {
        log.name: log.stat().st_size
        for log in sorted(logs.glob("*.log"))
        if log.name not in QUIET_LOGS
    }


def swallowed(logs: Path, marks: dict[str, int]) -> dict[str, int]:
    """Failures upstream's services logged and carried on from since `marks`,
    counted by log and by what was said. Empty when there were none."""
    found: dict[str, int] = {}
    for log in sorted(logs.glob("*.log")):
        if log.name in QUIET_LOGS:
            continue
        start = marks.get(log.name, 0)
        with log.open("rb") as handle:
            # A service that restarted began its log again.
            handle.seek(start if start <= log.stat().st_size else 0)
            text = handle.read().decode(errors="replace")
        for said in SWALLOWED:
            count = sum(said in line for line in text.splitlines())
            if count:
                found[f"{log.stem}: {said}"] = count
    return found


def ask_mcts(port: int, body: dict[str, Any], timeout: float = 24 * 3600) -> dict[str, Any]:
    """One synchronous tree search through the gateway; the payload, unwrapped."""
    url = f"http://127.0.0.1:{port}/api/tree-search/mcts/call-sync-without-token"
    request = urllib.request.Request(  # noqa: S310 (loopback)
        url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            answered = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        raise Failed(f"the gateway refused the search: {exc.code} {exc.read()[:400]!r}") from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise Failed(f"the gateway did not answer: {exc}") from exc
    if answered.get("status_code") not in (None, 200):
        raise Failed(f"upstream's search failed: {json.dumps(answered)[:400]}")
    result = answered.get("result") or {}
    if not result.get("uds"):
        raise Failed(f"no tree in the answer: {json.dumps(answered)[:400]}")
    return result


def _spelled(smiles: str, spelling: dict[str, str | None]) -> str:
    if ">>" in smiles:
        reactants, _, product = smiles.partition(">>")
        parts = sorted(spelling.get(part) or part for part in reactants.split("."))
        return ".".join(parts) + ">>" + (spelling.get(product) or product)
    return spelling.get(smiles) or smiles


def spelled(recording: trees.Recording, spelling: dict[str, str | None]) -> trees.Recording:
    """The same search with every molecule named as `spelling` names it.

    Both arms are passed through this before they are compared, with upstream's
    planner's spelling (`nix/golden/spell.py`): the port names a molecule as
    RDKit 2021.03.5 writes it and upstream's planner as 2026.3.6 does, and a
    route is the same route under either name. A reaction's reactants are put
    in order as well, since the order they were written in follows the names.
    """
    return recording.model_copy(
        update={
            "nodes": [
                node.model_copy(update={"smiles": _spelled(node.smiles, spelling)})
                for node in recording.nodes
            ],
            "edges": [(_spelled(a, spelling), _spelled(b, spelling)) for a, b in recording.edges],
            "routes": [sorted(_spelled(step, spelling) for step in route) for route in recording.routes],
        }
    )


def molecules(recording: trees.Recording) -> set[str]:
    """Every molecule a search names, reactions taken apart."""
    found: set[str] = set()
    for node in recording.nodes:
        for side in node.smiles.split(">>"):
            found.update(part for part in side.split(".") if part)
    return found


def _routes(recording: trees.Recording) -> set[tuple[str, ...]]:
    return {tuple(route) for route in recording.routes}


def _chemicals(recording: trees.Recording) -> set[str]:
    return {node.smiles for node in recording.nodes if ">>" not in node.smiles}


def _reactions(recording: trees.Recording) -> set[str]:
    return {node.smiles for node in recording.nodes if ">>" in node.smiles}


def _overlap(a: set[Any], b: set[Any]) -> dict[str, int]:
    return {"both": len(a & b), "only_upstream": len(a - b), "only_port": len(b - a)}


def compare(upstream: trees.Recording, port: trees.Recording) -> dict[str, Any]:
    """One target at one budget: what each arm found and how much is shared."""
    mine, theirs = _routes(upstream), _routes(port)
    out: dict[str, Any] = {
        "iterations": {"upstream": upstream.stats.iterations, "port": port.stats.iterations},
        "routes": _overlap(mine, theirs),
        "chemicals": _overlap(_chemicals(upstream), _chemicals(port)),
        "reactions": _overlap(_reactions(upstream), _reactions(port)),
        "same_routes": mine == theirs,
        "same_graph": upstream.edges == port.edges,
        "clock": [r.arm for r in (upstream, port) if r.stopped_by_the_clock],
    }
    if mine != theirs:
        out["examples"] = {
            "only_upstream": [list(r) for r in sorted(mine - theirs)[:2]],
            "only_port": [list(r) for r in sorted(theirs - mine)[:2]],
        }
    return out


@dataclasses.dataclass
class Summary:
    """Every target and budget, added up."""

    targets: int = 0
    failed: list[str] = dataclasses.field(default_factory=list)
    searches: int = 0
    by_the_clock: int = 0
    #: Searches in which either arm found a route: the only ones in which the
    #: routes could have differed.
    with_routes: int = 0
    same_routes: int = 0
    same_graph: int = 0
    routes: dict[str, int] = dataclasses.field(
        default_factory=lambda: {"both": 0, "only_upstream": 0, "only_port": 0}
    )
    #: At each target's largest budget alone: what a user who lets the search
    #: finish is shown.
    final_with_routes: int = 0
    final_same_routes: int = 0
    differing: list[str] = dataclasses.field(default_factory=list)

    @property
    def verdict(self) -> str:
        if not self.with_routes:
            return "undecided"
        return "confirmed" if self.same_routes == self.with_routes else "refuted"

    @property
    def why(self) -> str:
        if not self.with_routes:
            return (
                f"no route was found by either arm in any of {self.searches} search(es), "
                "so there was nothing that could have differed"
            )
        shared = self.routes["both"]
        total = shared + self.routes["only_upstream"] + self.routes["only_port"]
        said = (
            f"{self.same_routes} of {self.with_routes} search(es) that found a route found the "
            f"same routes; {shared} of {total} routes are in both arms "
            f"({self.routes['only_upstream']} only upstream's, {self.routes['only_port']} only the port's); "
            f"at each target's largest budget, {self.final_same_routes} of {self.final_with_routes}"
        )
        if self.failed:
            said += f"; upstream's stack did not answer for {len(self.failed)} target(s)"
        return said

    def as_json(self) -> dict[str, Any]:
        return {"verdict": self.verdict, "why": self.why, **dataclasses.asdict(self)}


def summarise(found: dict[str, dict[int, dict[str, Any]]], failed: list[str]) -> Summary:
    """`found` is target -> budget -> `compare`'s answer."""
    out = Summary(targets=len(found) + len(failed), failed=list(failed))
    for target, by_budget in found.items():
        top = max(by_budget) if by_budget else None
        for budget, one in sorted(by_budget.items()):
            out.searches += 1
            if one["clock"]:
                out.by_the_clock += 1
                continue
            routes = one["routes"]
            any_route = bool(routes["both"] or routes["only_upstream"] or routes["only_port"])
            out.same_graph += one["same_graph"]
            if not any_route:
                continue
            out.with_routes += 1
            out.same_routes += one["same_routes"]
            for key in out.routes:
                out.routes[key] += routes[key]
            if budget == top:
                out.final_with_routes += 1
                out.final_same_routes += one["same_routes"]
            if not one["same_routes"] and len(out.differing) < 12:
                out.differing.append(
                    f"{target} at {budget}: {routes['both']} shared, "
                    f"{routes['only_upstream']} only upstream's, {routes['only_port']} only the port's"
                )
    return out
