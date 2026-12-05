"""Run upstream's own tree search in this process, over worlds handed to it.

usage: search_in_process.py <mcts|retro_star> <cases.jsonl> <out.jsonl.gz>

Runs **inside upstream's own conda environment**, with the planner's pinned
source as the working directory, through

    nix run .#upstream-python-mcts -- <this script> mcts <cases> <out>
    nix run .#upstream-python-retro_star -- <this script> retro_star <cases> <out>

**What is upstream's here and what is not.** The planner class is imported
from upstream's module and not one line of it is patched: selection, the tree,
termination and path enumeration run as shipped. What is replaced is what the
planner *holds*: its constructor copies six module-level HTTP clients onto
`self` (`self.expand_one = expand_one`, …), and this assigns over three of
them after construction — the expander, the pricer and the historian — with
lookups into the case's world. That is the same seam the fixed expander uses
(`askcos_verify.expander`), moved from a socket at the gateway's edge to an
attribute on the object, which is what removes the gateway, Mongo and the
stack from a search and takes it from minutes to a fraction of a second.

**What that gives up, said once.** The gateway is not in the loop, so nothing
here says anything about the gateway: its request validation, its model-name
check, its expand-one memoisation. `tree_search_matches` on the fermenter is
still the measurement that covers those, over the hand-written table. This is
the measurement that covers *many trees*.

**The other three clients are left alone, and reaching one is a fault.** The
scorer, the pathway ranker and the reaction classifier are only called on
paths the port refuses (`max_scscore`, `score_trees`, `cluster_trees`). They
are replaced with something that raises, so a case that wandered onto one of
those paths fails here by name rather than timing out against a gateway that
is not there.

**A hole in the world is recorded, not answered.** Upstream's clients answer
neutrally when they fail — `0.0` from the pricer, zeroes from the historian —
so a world that was silent about a molecule would look like a service that
said "no". Every question the world could not answer is listed in `holes`, and
the reader refuses a case that has any.

**The clock.** `expansion_time` is set far past anything a table can take, and
`build_time` is reported as upstream measured it, so the reader's own test for
a clock-ended search (`trees.Recording.stopped_by_the_clock`) still applies.

One line out per search. A case with `sweep_to` is searched once at that
budget and then at every smaller one, which is how a table's routes are seen
appearing across budgets; the first line for a case carries `canonical`, what
upstream's own `canonicalize_smiles` made of every string the world mentions.
"""

import contextlib
import copy
import gzip
import io
import json
import os
import sys

PLANNERS = {
    "mcts": ("mcts_controller", "MCTS"),
    "retro_star": ("retro_star_controller", "RetroStar"),
}

FAR_PAST_ANY_TABLE = 10**9


class Unreachable:
    """A client the port's path never calls. Calling it is a fault in the case."""

    def __init__(self, name):
        self.name = name

    def __call__(self, *args, **kwargs):
        raise RuntimeError(
            f"upstream called its {self.name}, which no case here should reach: the "
            "port refuses that option, so there is nothing to compare"
        )


class World:
    """The callees, answering from one case's world and keeping what was asked."""

    def __init__(self, world):
        self.world = world
        self.asked = []
        self.holes = []

    def expand_one(self, smiles, expand_one_options=None, **_):
        self.asked.append(smiles)
        held = self.world["expansions"].get(smiles)
        if held is None:
            self.holes.append(f"expand_one({smiles!r})")
            return []
        # A copy: upstream keeps these dicts on its nodes and appends to their
        # lists, and the next search of the sweep must be handed the world as
        # written rather than as the last search left it.
        return copy.deepcopy(held)

    def pricer(self, smiles, source=None, canonicalize=False, **_):
        held = self.world["price"].get(smiles)
        if held is None:
            self.holes.append(f"price({smiles!r})")
            return 0.0, None
        return held["ppg"], copy.deepcopy(held.get("properties"))

    def historian(self, smiles, template_sets=None, canonicalize=False, **_):
        held = self.world["historian"].get(smiles)
        if held is None:
            self.holes.append(f"historian({smiles!r})")
            return {"as_reactant": 0, "as_product": 0}
        return dict(held)


def search(controller, class_name, options_module, case, budget):
    """One search, by upstream's own class, with its callees answering from the world."""
    planner = getattr(controller, class_name)()
    world = World(case["world"])
    planner.expand_one = world.expand_one
    planner.pricer = world.pricer
    planner.historian = world.historian
    planner.scscorer = Unreachable("scorer")
    planner.pathway_ranker = Unreachable("pathway ranker")
    planner.reaction_classifier = Unreachable("reaction classifier")

    build = dict(case["options"]["build_tree"])
    build["max_iterations"] = budget
    build["expansion_time"] = FAR_PAST_ANY_TABLE
    out = {"id": case["id"], "budget": budget}
    try:
        # Upstream narrates to stdout: a line per search and RDKit's own
        # complaints about what it cannot read. Kept out of the way, and
        # handed back if the search raised.
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            uds, stats = planner.get_buyable_paths(
                case["target"],
                options_module.ExpandOneOptions(),
                options_module.BuildTreeOptions(**build),
                options_module.EnumeratePathsOptions(**case["options"]["enumerate_paths"]),
            )
    except Exception as exc:  # noqa: BLE001 (that upstream raised is the recording)
        out.update(outcome="raised", why=f"{type(exc).__name__}: {exc}", asked=world.asked)
    else:
        out.update(outcome="searched", result={"uds": uds, "stats": stats}, asked=world.asked)
    out["holes"] = sorted(set(world.holes))
    return out


def strings_of(case):
    """Every string the planner could canonicalise: the target, each product,
    each outcome whole, and each outcome's fragments."""
    wanted = {case["target"]}
    for product, results in case["world"]["expansions"].items():
        wanted.add(product)
        for result in results:
            wanted.add(result["outcome"])
            wanted.update(result["outcome"].split("."))
    return sorted(wanted)


def chemistry(controller, case):
    """What upstream's own RDKit makes of the world's strings.

    From the planner's own module rather than from RDKit, as
    `record_rings.py` does it: what is recorded is the function the planner
    calls. The two planners differ exactly here — MCTS's returns `""` for what
    it cannot read and Retro*'s raises — so `None` is recorded for either, and
    the canonical form's own fragments are canonicalised too, since those are
    the strings the planner goes on to price and expand.
    """
    canonical = {}
    queue = strings_of(case)
    while queue:
        smiles = queue.pop()
        if smiles in canonical:
            continue
        try:
            answer = controller.canonicalize_smiles(smiles) or None
        except Exception:  # noqa: BLE001
            answer = None
        canonical[smiles] = answer
        if answer:
            queue.extend(part for part in [answer, *answer.split(".")] if part not in canonical)
    rings = {}
    count = getattr(controller, "number_of_rings", None)
    if count is not None:
        for smiles, answer in canonical.items():
            if answer and "." not in smiles:
                rings[smiles] = count(smiles)
    return canonical, rings


def main(argv):
    if len(argv) != 4 or argv[1] not in PLANNERS:
        print(__doc__, file=sys.stderr)
        return 2
    planner, cases_path, out_path = argv[1], argv[2], argv[3]
    module_name, class_name = PLANNERS[planner]

    # The module builds its API clients at import time from this. Nothing
    # here calls them; an address nothing listens on means a client that was
    # reached anyway fails rather than finding somebody's standing stack.
    os.environ["GATEWAY_URL"] = "http://127.0.0.1:9"
    # A script's own directory lands on `sys.path`, not the working directory,
    # and the planner's pinned source is the working directory (run 51).
    sys.path.insert(0, os.getcwd())
    import importlib  # noqa: PLC0415 (after the env is set)

    controller = importlib.import_module(module_name)
    options_module = importlib.import_module("options")

    searches = 0
    with open(cases_path) as cases, gzip.open(out_path, "wt") as out:
        for line in cases:
            if not line.strip():
                continue
            case = json.loads(line)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                canonical, rings = chemistry(controller, case)
            top = case.get("sweep_to") or case["options"]["build_tree"]["max_iterations"]
            first = search(controller, class_name, options_module, case, top)
            first["canonical"] = canonical
            first["rings"] = rings
            out.write(json.dumps(first) + "\n")
            searches += 1
            if not case.get("sweep_to") or first["outcome"] != "searched":
                continue
            # Every budget below the one that was enough. A search the tree
            # ended at iteration E is the same search at any budget past E,
            # so those are not run again.
            used = first["result"]["stats"]["total_iterations"]
            for budget in range(1, min(used, top)):
                out.write(json.dumps(search(controller, class_name, options_module, case, budget)) + "\n")
                searches += 1
    print(f"{planner}: {searches} search(es) -> {out_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
