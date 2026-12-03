"""Generated tables: many small worlds for a search to be compared over.

`expander.TABLE` is four molecules, written by hand so a person can check its
tree by eye. That is the right instrument for "does the comparison work" and
the wrong one for two questions it has been asked since:

- **Does a search lose a route to a rounding error?** Only observable at a
  budget where some routes have been found and others have not, and the hand
  table goes from none at two iterations to all at three (run 37).
- **Does the port agree with upstream anywhere but on that one tree?** One
  tree exercises one order of decisions.

A generated table answers both, and costs none of the fixtures recorded
against the hand table, because it is a *second* table rather than a larger
first one.

**What a table is here.** A *world*: everything a search's callees would
answer, for every question the search could ask — every expansion, every
price, every history lookup. It is total on purpose. A world that was silent
about a molecule would leave the two arms to fill the hole differently, and
`modules/mcts/src/recorded.rs` already refuses a recording with a hole in it
for that reason.

**Every draw is a hash of the seed and what it describes**, as
`expander.Jitter` is and for the same reason: a table has to be the same in
upstream's process, in the port's request and in the next run, and Python's
`random` would make that a matter of calling order.

**What the generator aims at**, each because upstream's search has a branch
that only it reaches:

| Feature | The branch |
|---|---|
| exact score ties | `ucb`'s stable sort, `min(…, key=visit_count)` returning the first minimum |
| near ties | the amplification question itself |
| a precursor shared by two reactions | a chemical with two predecessors: `_get_ancestors` walks the *first* |
| a precursor that is its own ancestor | the loop rejection in `_expand` |
| the same outcome twice in one expansion | "this Reaction node already exists", and the `max` of two scores |
| a dead end | an empty expansion marks the chemical done |
| a buyable intermediate | a terminal chemical is never expanded |
| buyable by price, by list, or both | `bool(ppg) or smiles in custom_buyables` |
| a price carried on the expansion | `precursor_prices` skips the pricer and tests against `properties=None` |
| an outcome RDKit cannot read | `canonicalize_smiles` returns `""` and the result is skipped |
| few distinct plausibilities | ties in the route sort, which `max_paths` then cuts |

The molecules are chemistry only in that RDKit reads them: straight chains
with one of eight ends, two of them aromatic. Whether each is its own canonical form is **checked by
upstream's own RDKit** where the table is used (`nix/golden/search_in_process.py`),
not assumed here, which has no RDKit to ask.
"""

from __future__ import annotations

import dataclasses
import hashlib
import struct
from typing import Any

from askcos_verify import expander

# Two of the ends carry rings, one and two of them. Retro*'s default value
# function is `number_of_rings`, which initialises every cost in its tree; over
# chains alone it is zero everywhere and the planner's ordering is decided by
# the scores with nothing to weigh them against.
_ENDS = ("", "O", "N", "Cl", "Br", "F", "c1ccccc1", "c1ccc2ccccc2c1")

#: What `canonicalize_smiles` cannot read. An unclosed branch, so the failure
#: is the parser's and does not depend on a valence model that moves between
#: RDKit versions.
UNREADABLE = "C(C"


def unit(*parts: object) -> float:
    """A fixed number in [0, 1), determined by `parts`."""
    key = "\x00".join(str(part) for part in parts)
    digest = hashlib.blake2b(key.encode(), digest_size=8).digest()
    (raw,) = struct.unpack(">Q", digest)
    return (raw >> 11) / float(1 << 53)


def molecule(index: int) -> str:
    """The `index`-th molecule: a chain of carbons with one of eight ends."""
    return "C" * (index // len(_ENDS) + 1) + _ENDS[index % len(_ENDS)]


@dataclasses.dataclass(frozen=True)
class Shape:
    """What kind of table a seed produces. Drawn from the seed, so that a run
    over many seeds covers many shapes without anybody choosing them."""

    molecules: int
    #: Molecules from this index on expand to nothing.
    leaves_from: int
    max_reactions: int
    max_precursors: int
    #: How far ahead a precursor may be drawn from: small makes deep trees.
    reach: int
    #: How often a precursor is drawn straight from the leaves instead. Without
    #: it a route has to walk the whole table to reach anything buyable, and
    #: nearly every budget finds no route at all — which is run 37's table
    #: again, only larger.
    shortcut: float
    tie: float
    near_tie: float
    back_edge: float
    duplicate: float
    buyable_leaf: float
    buyable_inner: float
    #: "price", "list" or "both": which input makes a chemical buyable.
    buyable_by: str
    priced_on_expansion: bool
    unreadable: float

    @classmethod
    def of(cls, seed: int) -> Shape:
        def draw(name: str) -> float:
            return unit("shape", seed, name)

        molecules = 40 + int(draw("molecules") * 80)
        return cls(
            molecules=molecules,
            leaves_from=int(molecules * (0.55 + 0.25 * draw("leaves"))),
            max_reactions=2 + int(draw("reactions") * 5),
            max_precursors=(1, 2, 2, 3)[int(draw("precursors") * 4)],
            reach=4 + int(draw("reach") * 12),
            shortcut=(0.15, 0.3, 0.5)[int(draw("shortcut") * 3)],
            tie=(0.0, 0.1, 0.4)[int(draw("tie") * 3)],
            near_tie=(0.2, 0.6)[int(draw("near") * 2)],
            back_edge=(0.0, 0.05, 0.15)[int(draw("back") * 3)],
            duplicate=(0.0, 0.0, 0.1)[int(draw("dup") * 3)],
            buyable_leaf=0.4 + 0.4 * draw("leaf"),
            buyable_inner=(0.0, 0.0, 0.03, 0.1)[int(draw("inner") * 4)],
            buyable_by=("price", "list", "both")[int(draw("by") * 3)],
            priced_on_expansion=draw("priced") < 0.2,
            unreadable=(0.0, 0.0, 0.0, 0.05)[int(draw("unreadable") * 4)],
        )


@dataclasses.dataclass(frozen=True)
class Reaction:
    """One row of a table: what a product is made from, and how it scores."""

    precursors: tuple[str, ...]
    score: float
    plausibility: float

    @property
    def outcome(self) -> str:
        return ".".join(self.precursors)


@dataclasses.dataclass(frozen=True)
class Table:
    seed: int
    shape: Shape
    target: str
    #: Every molecule the table mentions, each with its reactions in rank
    #: order. A molecule with none is a dead end, and is listed.
    reactions: dict[str, tuple[Reaction, ...]]
    #: What the pricer answers. Absent or zero is upstream's "not purchasable".
    prices: dict[str, float]
    #: `custom_buyables`: buyable because the request says so.
    named: tuple[str, ...]

    @property
    def molecules(self) -> tuple[str, ...]:
        return tuple(self.reactions)

    @property
    def buyable(self) -> frozenset[str]:
        return frozenset(self.named) | frozenset(s for s, ppg in self.prices.items() if ppg)


def generate(seed: int) -> Table:
    """The table for `seed`. A pure function: asked twice, the same table."""
    shape = Shape.of(seed)
    names = [molecule(i) for i in range(shape.molecules)]
    reactions: dict[str, tuple[Reaction, ...]] = {}
    for i, product in enumerate(names):
        if i >= shape.leaves_from:
            reactions[product] = ()
            continue
        rows: list[Reaction] = []
        # The target always has somewhere to go: a table whose target is a
        # dead end is one search of zero iterations, compared forty times.
        count = 1 + int(unit(seed, "count", i) * shape.max_reactions)
        score = 0.25 + 0.7 * unit(seed, "top", i)
        for rank in range(count):
            if rank:
                kind = unit(seed, "gap", i, rank)
                if kind < shape.tie:
                    pass  # an exact tie with the reaction above
                elif kind < shape.tie + shape.near_tie:
                    score -= 2e-3 * unit(seed, "near", i, rank)
                else:
                    score -= 0.05 + 0.2 * unit(seed, "far", i, rank)
                score = max(score, 1e-3)
            if rows and unit(seed, "dup", i, rank) < shape.duplicate:
                precursors = rows[-1].precursors
            elif unit(seed, "bad", i, rank) < shape.unreadable:
                precursors = (UNREADABLE,)
            else:
                precursors = _precursors(seed, shape, names, i, rank)
            plausibility = (0.76, 0.8, 0.9, 0.99)[int(unit(seed, "plaus", i, rank) * 4)]
            rows.append(Reaction(precursors, score, plausibility))
        reactions[product] = tuple(rows)

    buyable = []
    for i, name in enumerate(names):
        if i == 0:
            continue
        chance = shape.buyable_leaf if i >= shape.leaves_from else shape.buyable_inner
        if unit(seed, "buy", i) < chance:
            buyable.append((i, name))
    prices: dict[str, float] = {}
    named: list[str] = []
    for i, name in buyable:
        how = shape.buyable_by
        if how == "both":
            how = ("price", "list", "price+list")[int(unit(seed, "how", i) * 3)]
        if "price" in how:
            prices[name] = round(0.5 + 99 * unit(seed, "ppg", i), 2)
        if "list" in how:
            named.append(name)
    return Table(seed, shape, names[0], reactions, prices, tuple(named))


def _precursors(
    seed: int, shape: Shape, names: list[str], i: int, rank: int
) -> tuple[str, ...]:
    arity = 1 + int(unit(seed, "arity", i, rank) * shape.max_precursors)
    chosen: list[str] = []
    for slot in range(arity):
        if i and unit(seed, "back", i, rank, slot) < shape.back_edge:
            # At or before the product: a loop, which the search must refuse.
            index = int(unit(seed, "which-back", i, rank, slot) * (i + 1))
        elif unit(seed, "short", i, rank, slot) < shape.shortcut:
            span = len(names) - shape.leaves_from
            index = shape.leaves_from + int(unit(seed, "which-leaf", i, rank, slot) * span)
        else:
            ahead = min(shape.reach, len(names) - i - 1)
            index = i + 1 + int(unit(seed, "which", i, rank, slot) * ahead)
        if names[index] not in chosen:
            chosen.append(names[index])
    # Sorted, so the joined outcome has one spelling per set of precursors.
    # Whether that spelling is RDKit's canonical one is upstream's to say, and
    # the recorder writes down what it said.
    return tuple(sorted(chosen))


def world(table: Table, jitter: expander.Jitter | None = None) -> dict[str, Any]:
    """Everything the search's callees answer over `table`.

    The same shape as the `recording` half of the port's request
    (`modules/mcts/src/recorded.rs`), less `canonical`, which only upstream's
    RDKit can supply. Handing one structure to both arms is the point: there
    is no second description of the table for one of them to disagree with.

    `jitter` moves the model scores exactly as `expander.outcomes` does, keyed
    on the product and the rank, so a perturbed world is as much a pure
    function of its table as an unperturbed one.
    """
    expansions: dict[str, list[dict[str, Any]]] = {}
    for product, rows in table.reactions.items():
        results = []
        for rank, row in enumerate(rows, start=1):
            score, plausibility = row.score, row.plausibility
            if jitter is not None:
                score = jitter.score(score, product, rank)
                plausibility = jitter.plausible(plausibility, product, rank)
            properties: dict[str, Any] = {}
            if table.shape.priced_on_expansion and row.precursors != (UNREADABLE,):
                # `create_chemical_node` reads `ppg` from here instead of
                # asking the pricer, for the precursors this names.
                properties["precursor_prices"] = {
                    precursor: {"ppg": table.prices.get(precursor, 0.0)}
                    for precursor in row.precursors
                    if unit(table.seed, "carried", product, rank, precursor) < 0.5
                }
            results.append(
                {
                    "outcome": row.outcome,
                    "average_model_score": score,
                    "precursor_score": score,
                    "precursor_rank": rank,
                    "precursor_properties": properties,
                    "model_metadata": [
                        {
                            "direction": "retro",
                            "backend": "generated_table",
                            "model_name": "generated_table",
                            "attributes": {},
                            "model_score": score,
                            "normalized_model_score": score,
                            "rank": rank,
                            "source": {"table": "askcos_verify.tables", "seed": table.seed},
                        }
                    ],
                    "reaction_properties": {
                        "canonical_reaction_smiles": f"{row.outcome}>>{product}",
                        "mapped_smiles": None,
                        "plausibility": plausibility,
                        "reacting_atoms": [],
                    },
                }
            )
        expansions[product] = results
    return {
        "expansions": expansions,
        "price": {
            name: {"ppg": table.prices.get(name, 0.0), "properties": None}
            for name in table.molecules
        },
        "historian": {name: {"as_reactant": 0, "as_product": 0} for name in table.molecules},
    }
