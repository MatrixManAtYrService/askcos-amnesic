"""What upstream's pricer answers, and what the answer decides.

The pricer is the search's **terminating condition**. Under the default
`termination_logic` of `{"and": ["buyable"]}` a chemical node is terminal if
and only if `bool(ppg)`, so a disagreement here does not move a score — it
changes the *shape* of the tree, which is the hardest kind of divergence to
read backwards. That is why the rules live in one file that every arm imports,
the same discipline `plausibility.py` exists for: three arms that each spell
the rule out are three chances to spell it differently.

**Read at the pins in `flake.lock`**: `mcts` at `4cf5717`, `askcos2_core` at
`c768e56`.

The call on the search path is `mcts_controller.create_chemical_node`:

    purchase_price, pricer_properties = self.pricer(
        smiles=smiles,
        source=self.build_tree_options.buyables_source,
        canonicalize=False
    )

so four things are true of it, and all four are claims the port has to match:

1. **`canonicalize=False`.** The pricer does not canonicalize; it matches the
   string it is given against the `smiles` field of the `buyables`
   collection, exactly. The canonical spelling comes from the caller — MCTS
   canonicalizes its target with `Chem.MolToSmiles(mol, isomericSmiles=True)`
   and `expand_one` canonicalizes the precursors — so **the real risk in this
   component is upstream of it.** A spelling our RDKit renders differently is
   a catalogue miss, a miss is a non-terminal node, and a non-terminal node
   that should have been terminal sends the search somewhere else entirely.
   The lookup itself is a dictionary access; `docs/equivalence/chemistry.md`
   is where the claim that matters actually lives, and the catalogue is a
   corpus that claim has not yet been measured over.

2. **Lowest price wins, and a tie is resolved by Mongo's cursor order.**
   `min(cursor, key=lambda x: x["ppg"], default=None)` keeps the *first*
   document with the lowest price, over an unsorted `find`. `ppg` is
   unaffected — the minimum is the minimum — but `source` and `properties`
   come from whichever tied document the cursor happened to yield first. See
   `tie_is_arbitrary`.

3. **Error and miss are the same answer.** `PricerAPI.__call__` returns
   `0.0, None` for a connection error, for any other exception, and for an
   empty response body. A pricer that is down therefore reports that nothing
   in the world is purchasable, and the search never terminates on price
   rather than failing. Mirrored, not fixed: see `MISSING`.

4. **A catalogue row that does not validate prices as zero.** The response
   passes through `PricerResponse(**response)`, which requires `ppg: float`
   and `source: str`. A document missing `source`, or carrying a null one,
   raises inside the `try` and comes back as `0.0, None` — indistinguishable
   from not being in the catalogue at all. See `priced`.

   What that validation does *not* reject was measured against pydantic
   2.12.5 rather than assumed: lax mode coerces, so `ppg` of `"1.0"` or of
   `True` both pass. And the price upstream then uses is read from the raw
   body — `response.get("ppg", 0.0)`, not the validated model — so a string
   price validates and is carried into the tree *as a string*, where
   `bool("1.0")` makes the node terminal and the later `rxn["ppg"] <
   chem["ppg"]` raises `TypeError`. `price_is_a_string` on `Priced` is where
   that is recorded. No row in the four buyables files is known to do it; the point
   of writing it down is that the rule the comparison enforces must be
   upstream's rule, not a tidier one.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from typing import Any

from ferment.lab.lens import Entry, Lens
from pydantic import BaseModel

from askcos_verify.buyables import KEY

#: What upstream answers when it cannot answer: not purchasable, no
#: properties. The same value for a miss, a malformed row, a refused
#: connection and a raised exception, which is why an arm cannot report "the
#: pricer failed" by looking at the price alone.
MISSING: float = 0.0

#: The collection the lookup reads, and the field it matches on.
COLLECTION = "askcos.buyables"


def buyable(ppg: float | None) -> bool:
    """Would upstream call a chemical with this price terminal?

    `is_terminal`'s `buyable()` is `bool(ppg) or (custom_buyables and smiles
    in custom_buyables)`, and this is the first half: a plain truthiness test
    on the number.

    Two consequences worth stating, because `bool` is not `> 0`:

    - `None` is not buyable, which is what a missing `ppg` field becomes.
    - **A negative price is buyable.** Nothing on this path checks the sign.
      `max_ppg`, when it is set, does check (`0 < ppg <= max_ppg`), so a
      negative price is terminal under the default logic and not terminal
      under a price cap. The port must reproduce that, not improve on it.
    """
    return bool(ppg)


def priced(smiles: str, documents: list[dict[str, Any]]) -> Case:
    """Upstream's answer for `smiles`, given every catalogue row that matches it.

    The rows are the ones a `{"smiles": smiles}` find would yield, in cursor
    order — so the caller decides the order and this reproduces what `min`
    does with it.

    Returns the same `Case` a recording is made of, rather than a type of its
    own: the rules and the thing the comparison judges should not be two
    shapes that have to be kept in step.
    """
    rows = [d for d in documents if d.get(KEY) == smiles]
    if not rows:
        return Case(smiles=smiles, ppg=MISSING, buyable=False, source=None, rows=0)
    best = lowest(rows)
    raw = best.get("ppg")
    source = best.get("source")
    # `PricerResponse` requires both, so a row short of either comes back as
    # a miss. Recorded as unreadable rather than silently zeroed, so an arm
    # can say *why* it answered nothing.
    price = as_price(raw)
    tie = tie_is_arbitrary(rows)
    if price is None or not isinstance(source, str):
        return Case(
            smiles=smiles,
            ppg=MISSING,
            buyable=False,
            source=None,
            rows=len(rows),
            tie=tie,
            unreadable=True,
        )
    return Case(
        smiles=smiles,
        ppg=price,
        buyable=buyable(price),
        source=source,
        rows=len(rows),
        tie=tie,
        price_is_a_string=isinstance(raw, str),
    )


def as_price(raw: object) -> float | None:
    """`raw` as `ppg: float` would take it, or `None` if validation fails.

    Lax mode, which is what `PricerResponse(**response)` uses: a numeric
    string and a bool both pass, anything else does not. Measured against
    pydantic 2.12.5 rather than reasoned about — the first version of this
    rejected `"1.0"` and `True`, and would have had the comparison enforce a
    stricter catalogue than upstream accepts.
    """
    if isinstance(raw, bool):
        return float(raw)
    if isinstance(raw, (int, float)):
        return float(raw)
    if isinstance(raw, str):
        try:
            return float(raw)
        except ValueError:
            return None
    return None


def lowest(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The row `min(cursor, key=lambda x: x["ppg"])` would keep.

    Python's `min` returns the first of the equal minima, and the cursor is
    unsorted, so on a tie this is "whichever Mongo yielded first". Faithful
    rather than fixed: sorting here would make the port disagree with
    upstream on a catalogue that ties, which several of the four buyables
    files do for the common solvents.
    """
    return min(rows, key=lambda row: row.get("ppg", 0.0))


def tie_is_arbitrary(rows: list[dict[str, Any]]) -> bool:
    """Do two or more rows share the lowest price?

    Then `source` and `properties` are whatever the cursor's order made them,
    and an arm that compares them is comparing Mongo's storage layout. The
    comparison uses this to *exclude* those fields from the claim for that
    molecule, and to count how often it had to — a number worth watching,
    because it bounds how much of the catalogue the stronger claim covers.
    """
    if len(rows) < 2:
        return False
    prices = sorted(row.get("ppg", 0.0) for row in rows)
    return prices[0] == prices[1]


# -- the recording, and the lenses a comparison reads it through --------------


class Case(BaseModel):
    """One molecule's answer, as the arm that recorded it saw it."""

    smiles: str
    ppg: float
    buyable: bool
    #: Which catalogue the kept row came from. `None` for a miss, and for an
    #: arm that cannot say — upstream's own answer carries it, so both arms
    #: here do.
    source: str | None = None
    #: How many catalogue rows matched. Recorded because it is what makes the
    #: `source` claim decidable: at two or more rows sharing the lowest price
    #: the answer is Mongo's cursor order, not the data's.
    rows: int | None = None
    tie: bool = False
    unreadable: bool = False
    price_is_a_string: bool = False


class Recording(BaseModel):
    """One arm's answers over one corpus of molecules.

    `catalogue` and `sources` are inputs, not results: two arms that looked in
    different catalogues are not two readings of one thing, and the seed
    digest is the only fingerprint the 739,719 rows have here.
    """

    arm: str
    #: The seed key the buyables were loaded under (`stages.seed_key`).
    catalogue: str
    #: What `buyables_source` was set to, since `source == []` short-circuits
    #: the lookup to "nothing is purchasable" before Mongo is touched.
    sources: list[str] | None = None
    cases: list[Case]

    @property
    def found(self) -> int:
        """How many molecules the catalogue answered for."""
        return sum(1 for case in self.cases if case.buyable)

    @property
    def missed(self) -> int:
        return len(self.cases) - self.found

    @property
    def ties(self) -> int:
        return sum(1 for case in self.cases if case.tie)

    @property
    def cheapest(self) -> float | None:
        prices = [case.ppg for case in self.cases if case.buyable]
        return min(prices) if prices else None

    def as_json(self) -> dict[str, Any]:
        return self.model_dump()


def covered(*recordings: Recording) -> list[str] | None:
    """The molecules all the recordings cover, in order, or None if they differ."""
    first = [case.smiles for case in recordings[0].cases]
    for recording in recordings[1:]:
        if [case.smiles for case in recording.cases] != first:
            return None
    return first


def inputs_differ(a: Recording, b: Recording) -> list[str]:
    """Which inputs the two arms were not given alike.

    The catalogue is the input here, and its digest is the whole of its
    identity: an arm that read a Mongo somebody re-seeded in between is not
    comparable, and would otherwise report the reseed as a disagreement about
    chemistry.
    """
    out = []
    for field in ("catalogue", "sources"):
        mine, theirs = getattr(a, field), getattr(b, field)
        if mine != theirs:
            out.append(f"{field}: {mine!r} in {a.arm}, {theirs!r} in {b.arm}")
    return out


@dataclasses.dataclass(frozen=True, order=True)
class MoleculeKey:
    smiles: str


@dataclasses.dataclass(frozen=True)
class _OnRecording:
    recording: Recording


@dataclasses.dataclass(frozen=True)
class Buyable(_OnRecording, Lens[MoleculeKey, bool]):
    """Whether each molecule is purchasable.

    **The claim that matters**, and the reason this component is on the
    critical path at all: it is what `is_terminal` reads, so a difference
    here is a search that stops somewhere else. It is also a boolean, so no
    tolerance applies to it and none can be argued for.
    """

    name = "buyable"

    def read(self) -> Iterator[Entry[MoleculeKey, bool]]:
        for case in self.recording.cases:
            yield Entry(key=MoleculeKey(case.smiles), value=case.buyable)


@dataclasses.dataclass(frozen=True)
class Price(_OnRecording, Lens[MoleculeKey, float]):
    """Each molecule's price.

    Judged separately from `buyable` and after it: the number only reaches a
    tree through `max_ppg` and the reported total, while the decision reaches
    every node. Two arms can differ in the third decimal of a price and still
    search identically.
    """

    name = "ppg"

    def read(self) -> Iterator[Entry[MoleculeKey, float]]:
        for case in self.recording.cases:
            yield Entry(key=MoleculeKey(case.smiles), value=case.ppg)


@dataclasses.dataclass(frozen=True)
class Catalogue(_OnRecording, Lens[MoleculeKey, str]):
    """Which catalogue each answer came from, where that is decidable.

    Molecules whose lowest price is tied are **left out**, not compared and
    excused: on a tie the answer is whichever row Mongo's unsorted cursor
    yielded first, so a claim about them would be a claim about storage
    layout. Leaving them out is what makes the rest of the claim mean
    something, and `ties` in the stats says how much was left out.
    """

    name = "catalogue"

    def read(self) -> Iterator[Entry[MoleculeKey, str]]:
        for case in self.recording.cases:
            if case.tie or case.source is None:
                continue
            yield Entry(key=MoleculeKey(case.smiles), value=case.source)


def with_ties(recording: Recording, tied: set[str]) -> Recording:
    """Mark the molecules whose lowest price the catalogue leaves ambiguous.

    **Why this is stamped on rather than recorded by an arm.** A tie is a
    property of the catalogue, which both arms read, and not of either arm's
    answer: upstream's service returns one row and never says how many
    matched, so it *cannot* know. Run 38 is what happens when the `Catalogue`
    lens filters on a field only one arm can fill — the rules arm skipped its
    two tied molecules, the service arm kept them, the lens compared different
    sets of keys, and the comparison reported "the same molecule was answered
    from different catalogues" about molecules neither arm had disagreed
    about. `buyable` and `prices` both confirmed; the only refutation was the
    instrument's own asymmetry.

    The discipline this restores is the one the in-scope set has to obey
    everywhere here: what a claim covers must be computable *before* the
    comparison, from the inputs, and alike for both arms. Deriving it from an
    answer makes the claim's scope a function of the thing being judged.
    """
    return recording.model_copy(
        update={
            "cases": [
                case.model_copy(update={"tie": case.smiles in tied}) for case in recording.cases
            ]
        }
    )
