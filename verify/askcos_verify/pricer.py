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
from typing import Any

#: What upstream answers when it cannot answer: not purchasable, no
#: properties. The same value for a miss, a malformed row, a refused
#: connection and a raised exception, which is why an arm cannot report "the
#: pricer failed" by looking at the price alone.
MISSING: float = 0.0

#: The collection the lookup reads, and the field it matches on.
COLLECTION = "askcos.buyables"
KEY = "smiles"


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


@dataclasses.dataclass(frozen=True)
class Priced:
    """One molecule's answer, in the form the comparison judges.

    `ppg` and `buyable` are separate fields on purpose. `buyable` is what
    decides the tree and is the claim that must hold exactly; `ppg` is a
    number that only enters the tree through `max_ppg` and the reported
    price, and a difference in it is worth a tolerance.
    """

    smiles: str
    ppg: float
    source: str | None
    #: True when the row was in the catalogue but `PricerResponse` could not
    #: validate it — a missing or null `source`, a `ppg` pydantic will not
    #: coerce. Upstream cannot tell this from a miss; the comparison can, and
    #: should, because two arms agreeing on `0.0` for different reasons is
    #: not agreement.
    unreadable: bool = False
    #: True when `ppg` was a *string* in the document. Pydantic's lax mode
    #: validates it, and upstream then reads the price from the raw body
    #: rather than from the validated model — so what it carries into the
    #: tree is still the string: terminal, because `bool("1.0")`, and fatal
    #: to `rxn["ppg"] < chem["ppg"]` further up, which raises `TypeError`
    #: between `str` and `float`. A bool is not in this class: pydantic takes
    #: it and Python's arithmetic takes it too. Recorded, not emulated.
    price_is_a_string: bool = False

    @property
    def terminal(self) -> bool:
        return buyable(self.ppg)


def priced(smiles: str, documents: list[dict[str, Any]]) -> Priced:
    """Upstream's answer for `smiles`, given every catalogue row that matches it.

    The rows are the ones a `{"smiles": smiles}` find would yield, in cursor
    order — so the caller decides the order and this reproduces what `min`
    does with it.
    """
    rows = [d for d in documents if d.get(KEY) == smiles]
    if not rows:
        return Priced(smiles=smiles, ppg=MISSING, source=None)
    best = lowest(rows)
    raw = best.get("ppg")
    source = best.get("source")
    # `PricerResponse` requires both, so a row short of either comes back as
    # a miss. Recorded as unreadable rather than silently zeroed, so an arm
    # can say *why* it answered nothing.
    price = _as_pydantic_would(raw)
    if price is None or not isinstance(source, str):
        return Priced(smiles=smiles, ppg=MISSING, source=None, unreadable=True)
    return Priced(
        smiles=smiles, ppg=price, source=source, price_is_a_string=isinstance(raw, str)
    )


def _as_pydantic_would(raw: object) -> float | None:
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
