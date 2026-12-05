"""What "the same tree search" means, as lenses, and what stopped the search.

Upstream's MCTS answers with a graph of every chemical and reaction it
explored, a set of enumerated routes, and a handful of statistics. Deciding
what of that is the answer took reading its loop (`mcts_controller.py`), and
these are the decisions:

- **The graph is the answer.** Which chemicals were reached, which reactions
  joined them, and which of them the search called terminal. Two searches that
  explored the same graph took the same decisions, because the graph is built
  by those decisions and nothing else.
- **Node ids in the routes are not.** `enumerate_paths` labels a route's nodes
  with fresh UUID4s per run, and hands back `uuid2smiles` to read them. So a
  route is recorded as the set of its reaction SMILES, resolved through that
  map; a bare `!=` on the route documents would refuse two identical searches.
- **Times are never part of it.** `build_time`, `path_time` and
  `first_path_time` measure the machine, and nothing about them is a property
  of the search. They are recorded for people and never claimed.
- **Scores are compared by difference, like template relevance's.** The tree
  carries a model score and a plausibility per reaction node; with a fixed
  expander these should be identical, and comparing by delta says *how far
  off* rather than only *whether*, which is the difference between a finding
  and a mystery.
- **What stopped the search has to be claimed first.** The loop is
  `while elapsed < expansion_time and not done`, so wall-clock time is a hard
  outer bound sitting next to the iteration count. A search the clock stopped
  explored however much that machine managed in the time, which is not a
  function of the inputs and so is not comparable to anything. `bound` reads
  the statistics and says which one it was; a recording the clock stopped is
  reported undecided rather than compared, because a comparison of two such
  runs that happened to agree would be luck reported as evidence.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from ferment.lab.lens import Entry, Lens
from pydantic import BaseModel

# The reaction scores a fixed expander hands out are exact, so this is tighter
# than template relevance's 1e-6: any drift at all would be the search's own
# arithmetic, which is worth seeing.
SCORE_TOLERANCE = 1e-9

# How close to `expansion_time` counts as having spent it. The loop checks the
# clock between iterations and `build_time` covers a little more than the loop,
# so the two never match exactly.
CLOCK_MARGIN = 1.0


class Options(BaseModel):
    """The knobs a recording was made with: part of the recording, because two
    searches run with different bounds are not two readings of one thing."""

    max_iterations: int
    expansion_time: int
    max_depth: int
    max_branching: int
    custom_buyables: list[str] = []


class Stats(BaseModel):
    iterations: int
    chemicals: int
    reactions: int
    templates: int
    paths: int
    # Kept for people and never claimed; see the module docstring.
    build_seconds: float | None = None
    path_seconds: float | None = None


class Node(BaseModel):
    """One chemical or reaction the search reached, as the answer describes it.

    Only fields the answer really carries. Upstream's `get_graph_from_tree`
    deletes every node attribute outside `PATH_KEY_DICT` before serialising,
    so the search's own bookkeeping — `expanded`, `done`, the visit counts, the
    estimated values — never leaves the module. An earlier version of this
    recorded `expanded` and `done` anyway: both read `False` on every node of
    every run, which compared equal and so confirmed a claim that measured
    nothing. Two searches can disagree about those and still be called the
    same by this lens; what the lens can see is the graph and the decisions
    that survive serialisation.
    """

    smiles: str
    # Whether the search stopped here. With a real buyables catalogue this is
    # the catalogue's answer, and `ppg` is the price it gave.
    terminal: bool
    # What the pricer found, per gram, under the name upstream stores it by
    # (`purchase_price`): the evidence that termination came from the data
    # rather than from a stop list. **0.0 means not purchasable** — that is
    # upstream's own convention (`is_terminal` reads `bool(ppg)`, and
    # `full_update` comments "Price of 0 indicates that the chemical is not
    # buyable"), not a price. None on reaction nodes, which have no price of
    # their own until paths are enumerated.
    ppg: float | None = None
    # Reaction nodes carry these; chemical nodes do not.
    model_score: float | None = None
    plausibility: float | None = None


class Recording(BaseModel):
    """One arm's search over one target."""

    arm: str
    target: str
    options: Options
    stats: Stats
    nodes: list[Node]
    edges: list[tuple[str, str]]
    routes: list[list[str]]  # each route as its reaction SMILES, sorted
    expansions: list[str]  # what the expander was asked, in order

    @property
    def stopped_by_the_clock(self) -> bool:
        """Did wall-clock time end this search rather than something about the tree?

        Measured, not inferred: MCTS reports how long `build_tree` took, and
        its loop runs `while elapsed < expansion_time`, so a search that spent
        its whole allowance is one the clock ended. Using a duration this way
        is not the same as comparing durations between arms, which this module
        refuses to do — the question here is only whether *this* arm reached
        *its own* limit.

        The first version of this guessed instead, from whether every chemical
        had been expanded, and called a search that finished in 0.07 seconds
        "stopped by the clock" because the table had run out before the depth
        limit did. A search can end for several reproducible reasons — the
        target is done, selection backtracks to the root, the depth bound
        bites — and none of them is visible in that test.
        """
        if self.stats.build_seconds is None:
            return False
        return self.stats.build_seconds >= self.options.expansion_time - CLOCK_MARGIN

    @property
    def bound(self) -> str:
        """What ended this search, in a word: the clock, the iteration bound,
        or the tree itself running out — the last being the best ending for a
        comparison, because it means the whole table was explored."""
        if self.stopped_by_the_clock:
            return "clock"
        if self.stats.iterations >= self.options.max_iterations:
            return "iterations"
        return "tree"

    @property
    def terminated_by(self) -> str:
        """Which input decided where this search stopped: `"list"` or `"catalogue"`.

        Buyability is an input to the search, and there are two ways to supply
        it. A `custom_buyables` list is small, explicit, and sits inside the
        recording, so two implementations can be handed character-for-character
        the same one and the depth of the tree is chosen rather than
        discovered. A seeded catalogue is the input a user actually has, and it
        is 739,719 rows whose only fingerprint here is the seed digest.

        Both are worth comparing over, and neither is more honest than the
        other — what would be dishonest is not saying which one a recording
        used, since the trees differ in depth and a reader would otherwise
        read the difference as the search's.

        **Read off the nodes, not off the options**, because the two inputs
        are an `or`: `is_terminal`'s `buyable()` is `bool(ppg) or smiles in
        custom_buyables`, so naming a list cannot *stop* the catalogue from
        terminating anything. Run 35 was launched with `buyables=leaves` and
        the priced `bkms` profile, and this property — then a test of whether
        the list was non-empty — reported `list` for a search that the
        catalogue had ended after one expansion: salicylic acid was terminal
        at $0.23, not because it was named. The misattribution is the part
        worth guarding against, since a reader who trusts it reads the depth
        of the tree as the list's choice.
        """
        by_list, by_catalogue = self.terminations
        if by_list and by_catalogue:
            return "both"
        if by_list:
            return "list"
        if by_catalogue:
            return "catalogue"
        return "nothing"

    @property
    def terminations(self) -> tuple[int, int]:
        """How many terminal chemicals each input accounts for: (list, catalogue).

        A node with a price was terminated by the catalogue, whether or not it
        was also named — `bool(ppg)` is the first operand of the `or` and
        decides on its own. A node that is terminal with no price can only
        have been named. The two therefore partition the terminal chemicals,
        and a node that is terminal with neither would be a contradiction this
        would show as neither.
        """
        named = set(self.options.custom_buyables)
        by_list = by_catalogue = 0
        for node in self.nodes:
            if not node.terminal:
                continue
            if node.ppg:
                by_catalogue += 1
            elif node.smiles in named:
                by_list += 1
        return by_list, by_catalogue

    @property
    def priced(self) -> int:
        """How many of the search's leaves the pricer put a price on.

        This replaced a `target_done` that read `tree.nodes[target]["done"]`:
        upstream deletes that attribute before answering (see `Node`), so the
        property was always False and said so in every report, including of
        searches that had explored the whole table. What can be asked of the
        answer is how many chemicals it stopped at with a price, which is the
        question that matters once a real catalogue is seeded — a search that
        terminates with nothing priced terminated on something else.

        A price of zero is not a price: upstream stores 0.0 for a chemical the
        pricer did not find, and reads it back as "not buyable".
        """
        return sum(1 for node in self.nodes if node.terminal and (node.ppg or 0) > 0)


def _is_chemical(smiles: str) -> bool:
    return ">>" not in smiles


def read(path: Path | str) -> Recording:
    """A recording from disk. The arm is in the file: a recording that had to
    be told which arm it came from could be relabelled by the reader."""
    return Recording(**json.loads(Path(path).read_text()))


def from_response(
    result: dict[str, Any], *, arm: str, target: str, options: Options, expansions: list[str]
) -> Recording:
    """Turn the search's result into a recording.

    `result` is the payload itself, not the envelope around it: the gateway
    answers `{"status_code", "message", "result"}` and the module answers
    `{"status", "error", "results"}`, so the caller unwraps and this takes
    what is inside. It holds `uds` — `node_dict` (by SMILES), `graph` (links,
    by SMILES), `pathways` (links, by UUID) and `uuid2smiles` — and `stats`.
    A missing piece raises rather than recording a tree with holes in it.
    """
    uds, raw_stats = result["uds"], result["stats"]
    nodes = [
        Node(
            smiles=smiles,
            terminal=bool(node.get("terminal", False)),
            # `purchase_price` is the attribute MCTS sets; `ppg` is the copy
            # `full_update` makes during path enumeration, and is absent from the
            # tree the module answers with. Reading only `ppg` is how run 21
            # reported every price as null.
            ppg=_number(node.get("purchase_price", node.get("ppg"))),
            model_score=_number(node.get("rxn_score_from_model")),
            plausibility=_number(node.get("plausibility")),
        )
        for smiles, node in sorted(uds["node_dict"].items())
    ]
    edges = sorted((link["source"], link["target"]) for link in uds["graph"])
    uuid2smiles = uds["uuid2smiles"]
    routes = sorted(
        sorted(
            uuid2smiles.get(link["target"], link["target"])
            for link in route
            if ">>" in uuid2smiles.get(link["target"], "")
        )
        for route in uds["pathways"]
    )
    stats = Stats(
        iterations=raw_stats["total_iterations"],
        chemicals=raw_stats["total_chemicals"],
        reactions=raw_stats["total_reactions"],
        templates=raw_stats["total_templates"],
        paths=raw_stats["total_paths"],
        build_seconds=_number(raw_stats.get("build_time")),
        path_seconds=_number(raw_stats.get("path_time")),
    )
    return Recording(
        arm=arm,
        target=target,
        options=options,
        stats=stats,
        nodes=nodes,
        edges=edges,
        routes=routes,
        expansions=expansions,
    )


def _number(value: Any) -> float | None:
    return None if value is None else float(value)


@dataclasses.dataclass(frozen=True, order=True)
class NodeKey:
    smiles: str


@dataclasses.dataclass(frozen=True, order=True)
class RouteKey:
    position: int


@dataclasses.dataclass(frozen=True)
class Shape:
    terminal: bool
    ppg: float | None


@dataclasses.dataclass(frozen=True)
class Route:
    reactions: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class Counts:
    chemicals: int
    reactions: int
    templates: int
    paths: int
    #: How many expansion iterations the search ran.
    #:
    #: Here rather than only in the reported statistics because of what run 57
    #: found: the gateway memoises expand-one answers, so a planner that asks
    #: about one chemical twice has its second request answered from Mongo and
    #: the expander never sees it. `Asked` therefore compares what the
    #: *expander witnessed*, which is a weaker thing than what the planner
    #: asked — and this is the number that is not weaker, because every
    #: iteration of either planner's loop is exactly one `expand_one` call.
    #: Without it, a port that performed a different number of expansions and
    #: reached the same molecules would pass.
    iterations: int


@dataclasses.dataclass(frozen=True)
class _OnRecording:
    recording: Recording


@dataclasses.dataclass(frozen=True)
class Explored(_OnRecording, Lens[NodeKey, Shape]):
    """Every node the search reached, whether it stopped there, and at what price.

    First of the lenses: if two searches explored different graphs, every
    other difference is a consequence of that one. The price is in it because
    with a seeded catalogue the stopping decision *is* a lookup — two searches
    that called the same chemical terminal at different prices read different
    data, which is worth a refutation rather than a shrug."""

    name = "explored"

    def read(self) -> Iterator[Entry[NodeKey, Shape]]:
        for node in self.recording.nodes:
            yield Entry(key=NodeKey(node.smiles), value=Shape(node.terminal, node.ppg))


@dataclasses.dataclass(frozen=True)
class Joins(_OnRecording, Lens[NodeKey, tuple[str, ...]]):
    """Which chemicals each node leads to: the graph's edges, by SMILES."""

    name = "joins"

    def read(self) -> Iterator[Entry[NodeKey, tuple[str, ...]]]:
        by_source: dict[str, list[str]] = {}
        for source, target in self.recording.edges:
            by_source.setdefault(source, []).append(target)
        for source, targets in sorted(by_source.items()):
            yield Entry(key=NodeKey(source), value=tuple(sorted(targets)))


@dataclasses.dataclass(frozen=True)
class Routes(_OnRecording, Lens[RouteKey, Route]):
    """The enumerated routes, each as its reactions, UUIDs resolved away."""

    name = "routes"

    def read(self) -> Iterator[Entry[RouteKey, Route]]:
        for position, route in enumerate(self.recording.routes):
            yield Entry(key=RouteKey(position), value=Route(tuple(route)))


@dataclasses.dataclass(frozen=True)
class Asked(_OnRecording, Lens[NodeKey, int]):
    """What the expander was asked, and how often.

    Not a property of the tree, and that is the point: a run served a cached
    answer, or one that never reached the expander at all, leaves a tree that
    looks ordinary. The questions are the only record that the search did its
    own work.

    **What this can and cannot see, found by run 57.** The gateway memoises
    expand-one answers (`askcos2_core/utils/cache.py`, keyed on the request
    and dropped only when the gateway restarts), so when a planner asks about
    the same chemical twice the expander witnesses one request. MCTS never
    does — it keys a node on the SMILES — but Retro* makes a node per
    occurrence and asks again, and run 57 recorded five asks from the port
    against three from upstream for identical trees.

    So this lens compares **what the expander witnessed**, and the port's
    recording has the gateway's own rule applied to it on the way in
    (`askcos_verify.searches.through_the_gateway_cache`) so that both arms
    record the same thing. What that leaves uncompared — how often the planner
    asked — is `Counts.iterations`, which is claimed by `Totals`.
    """

    name = "asked"

    def read(self) -> Iterator[Entry[NodeKey, int]]:
        counts: dict[str, int] = {}
        for smiles in self.recording.expansions:
            counts[smiles] = counts.get(smiles, 0) + 1
        for smiles, count in sorted(counts.items()):
            yield Entry(key=NodeKey(smiles), value=count)


@dataclasses.dataclass(frozen=True)
class Totals(_OnRecording, Lens[NodeKey, Counts]):
    """The search's own counts, which should follow from the graph but are
    worth claiming separately: they are what upstream reports to a caller.

    `iterations` is in here as of run 57, and `Counts` says why."""

    name = "totals"

    def read(self) -> Iterator[Entry[NodeKey, Counts]]:
        s = self.recording.stats
        yield Entry(
            key=NodeKey(self.recording.target),
            value=Counts(
                chemicals=s.chemicals,
                reactions=s.reactions,
                templates=s.templates,
                paths=s.paths,
                iterations=s.iterations,
            ),
        )


@dataclasses.dataclass(frozen=True)
class ScoreDrift:
    compared: int
    worst: float
    where: str | None
    within: bool


def score_deltas(a: Recording, b: Recording, tolerance: float = SCORE_TOLERANCE) -> ScoreDrift:
    """How far the reaction scores moved between two recordings.

    Only nodes both recordings hold, and only those where both carry a score:
    a chemical node has none, and claiming otherwise would compare None with
    None and call it agreement.
    """
    theirs = {node.smiles: node for node in b.nodes}
    compared, worst, where = 0, 0.0, None
    for node in a.nodes:
        other = theirs.get(node.smiles)
        if other is None:
            continue
        for field in ("model_score", "plausibility"):
            mine, yours = getattr(node, field), getattr(other, field)
            if mine is None or yours is None:
                continue
            compared += 1
            delta = abs(mine - yours)
            if delta > worst:
                worst, where = delta, f"{node.smiles} {field}"
    return ScoreDrift(compared=compared, worst=worst, where=where, within=worst <= tolerance)


def covered(*recordings: Recording) -> str | None:
    """The target all the recordings are about, or None if they disagree."""
    targets = {recording.target for recording in recordings}
    return targets.pop() if len(targets) == 1 else None


def options_differ(a: Options, b: Options, left: str = "held", right: str = "asked") -> list[str]:
    """Which of two option sets disagree, field by field, as readable phrases."""
    out = []
    for field in type(a).model_fields:
        mine, theirs = getattr(a, field), getattr(b, field)
        if mine != theirs:
            out.append(f"{field}: {mine!r} {left}, {theirs!r} {right}")
    return out


def inputs_differ(a: Recording, b: Recording) -> list[str]:
    """Which of the search's inputs the two recordings were not given alike.

    Everything in `Options`, field by field, reported as readable phrases. The
    comparison is a claim about implementations — the same inputs giving the
    same outputs — so it is only well posed when the inputs really were the
    same, and two arms that agree under different bounds have demonstrated
    nothing. Both the target and the expander's table are checked elsewhere
    (`covered`, and the `asked` lens); this is the rest of it.
    """
    return options_differ(a.options, b.options, f"in {a.arm}", f"in {b.arm}")
