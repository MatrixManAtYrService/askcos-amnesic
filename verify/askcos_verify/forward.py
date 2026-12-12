"""What "the same products" means.

The forward predictor answers a set of reactants with a ranked list of
products, each with a score, a probability and a weight. It gets there
through three decisions and a merge: the eighty best of the classifier's
scores, the sixteen of those that are changes, the hundred best-ranked of
up to 1500 candidates, and then every candidate that wrote the same major
product folded into one row.

So the list is judged by what a chemist reads off it, and not row by row:

- **The first product is a decision**, and it is claimed exactly: the same
  molecule, by the text RDKit gives it. Unless it is tied: where one arm's
  first product is in the other's list with the probability of that arm's
  own first, to rounding, the two are the two ways round one tie (a
  tetrazole alkylated on either of two nitrogens that are one nitrogen by
  symmetry), and neither arm ranked anything above anything.
- **The rest is a distribution.** How much probability each product was
  given, compared product by product; the claim is that little of it moved.
  This is what makes a tie harmless: a molecule with a symmetry has
  candidates that score alike but for the order they were summed in, and
  which of two such is ranked first, or which of two is kept when both wrote
  the same molecules, is that noise on either side. A tie moves the
  probability of nothing by more than rounding. A product one side has and
  the other has not moves all of its probability.
- **Scores and weights are numbers**, compared where both sides named the
  product.

- **A cut that fell in a tie is set aside, and counted.** Upstream keeps the
  eighty best scores, then the sixteen best changes, then the hundred best
  candidates. Where the last kept and the first dropped score alike, which
  is kept is rounding, upstream's as much as the port's, and the candidates
  are different candidates from there on: neither answer is the other's to
  match. The port records how much room each cut had; a request whose
  distribution moved *and* whose sixteen changes were cut in a tie is not
  held against either arm. Any other is.

A request neither arm could answer is agreed about too: upstream's service
catches every exception and answers FAIL. That it failed is compared; its
words, which are a traceback, are not.

Reported and not claimed: for how many requests the two lists are the same
text from top to bottom.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from ferment.flow.predict import Judgement, Verdict, overall
from pydantic import BaseModel

#: The most probability that may sit on products the two lists do not share
#: or weigh differently, of the 1 a list holds. The port against upstream's
#: own code on one machine: 4e-5 a product, over 64 requests
#: (`nix/forward_wldn5`).
MOVED_TOLERANCE = 1e-3
#: On a score, which is a log: the same probes, 0.016.
SCORE_TOLERANCE = 0.1
#: And relative, for the scores that are not small: an element the networks
#: have no name for (deuterium, say) sends them past -100,000, where one
#: float32 is 0.016 wide and the last few of them are the summing order's.
SCORE_RELATIVE = 1e-5
#: Two probabilities that are one tie.
TIE = 1e-6
#: Two scores at a cut that are one tie. The classifier's are in the tens to
#: the thousands and agree with upstream's to 8e-8 of the largest, the
#: ranker's to 2e-5 (`modules/forward_wldn5`'s probes).
CUT_TIE = 1e-3
#: On an average molecular weight, in daltons.
WEIGHT_TOLERANCE = 1e-2

SHOWN = 20


class Case(BaseModel):
    """One request, as the arm that recorded it answered it: `products` is
    the service's first list of outcomes, None where it failed."""

    model: str
    reactants: str
    products: list[dict[str, Any]] | None = None
    failed: str | None = None
    ms: float | None = None
    #: The room each cut had, where the arm knows: `kept`, `core`, `written`.
    margins: dict[str, float | None] | None = None

    @property
    def cut_in_a_tie(self) -> str | None:
        """`core`, if that cut had no room.

        Only that one. The eightieth score and the hundredth candidate are
        far down their lists, where a tie is common and moves next to
        nothing; the sixteen changes are what every candidate is made of.
        """
        room = (self.margins or {}).get("core")
        return "core" if room is not None and abs(room) <= CUT_TIE else None

    @property
    def named(self) -> list[str]:
        return [one["outcome"]["smiles"] for one in self.products or []]


class Recording(BaseModel):
    arm: str
    #: What a removed bond read as on this arm, where the arm knows.
    removed_bond_reads_as_it_was: bool | None = None
    rdkit: str | None = None
    cases: list[Case]

    @property
    def answered(self) -> int:
        return sum(1 for case in self.cases if case.products is not None)


def from_port(read: dict[str, Any], arm: str = "tab") -> Recording:
    """`nix/forward_wldn5/run.mjs`'s file as a recording."""
    return Recording(
        arm=arm,
        removed_bond_reads_as_it_was=read.get("removed_bond_reads_as_it_was"),
        rdkit=read.get("rdkit"),
        cases=[
            Case(
                model=one["model"],
                reactants=one["reactants"],
                products=one["results"][0] if one.get("results") else None,
                failed=one.get("failed"),
                ms=one.get("ms"),
                margins=one.get("margins"),
            )
            for one in read["cases"]
        ],
    )


def moved(mine: list[dict[str, Any]], theirs: list[dict[str, Any]]) -> float:
    """The probability that is not on the same product in both lists."""
    left = {one["outcome"]["smiles"]: one["prob"] for one in mine}
    right = {one["outcome"]["smiles"]: one["prob"] for one in theirs}
    return sum(abs(left.get(smiles, 0.0) - right.get(smiles, 0.0)) for smiles in left.keys() | right.keys())


def tied(mine: list[dict[str, Any]], theirs: list[dict[str, Any]]) -> bool:
    """Whether `theirs`' first product is, in `mine`, level with `mine`'s first."""
    if not mine or not theirs:
        return False
    level = [one["outcome"]["smiles"] for one in mine if abs(one["prob"] - mine[0]["prob"]) <= TIE]
    return theirs[0]["outcome"]["smiles"] in level


@dataclasses.dataclass(frozen=True)
class Comparison:
    arms: tuple[str, str]
    requests: int
    judgements: list[Judgement]
    stats: dict[str, Any]

    @property
    def verdict(self) -> Verdict:
        return overall(self.judgements)

    def as_json(self) -> dict[str, Any]:
        return {
            "arms": list(self.arms),
            "requests": self.requests,
            "verdict": self.verdict,
            "stats": self.stats,
            "claims": [j.model_dump() for j in self.judgements],
        }


CLAIMS = ("answered", "first", "distribution", "numbers")


def judge(
    a: Recording,
    b: Recording,
    *,
    moved_tolerance: float = MOVED_TOLERANCE,
    score_tolerance: float = SCORE_TOLERANCE,
    weight_tolerance: float = WEIGHT_TOLERANCE,
) -> Comparison:
    """Judge two recordings of the forward predictor against each other."""
    names = (a.arm, b.arm)
    stats: dict[str, Any] = {
        "requests": {a.arm: len(a.cases), b.arm: len(b.cases)},
        "answered": {a.arm: a.answered, b.arm: b.answered},
    }

    def claim(lens: str, prediction: str, verdict: Verdict, why: str, differing: list[Any] | None = None) -> Judgement:
        return Judgement(
            prediction=f"{prediction} in {names[0]} and {names[1]}",
            lens=lens,
            arms=list(names),
            verdict=verdict,
            why=why,
            differences=len(differing or []),
            deltas=(differing or [])[:SHOWN],
        )

    predictions = {
        "answered": "answered: every request answered or failed alike",
        "first": "first: the same product ranked first",
        "distribution": f"distribution: under {moved_tolerance:g} of the probability on other products or weighed otherwise",
        "numbers": "numbers: every shared product's score and weight within tolerance",
    }

    def refuse(why: str) -> Comparison:
        return Comparison(names, 0, [claim(lens, predictions[lens], "undecided", why) for lens in CLAIMS], stats)

    if [(case.model, case.reactants) for case in a.cases] != [(case.model, case.reactants) for case in b.cases]:
        return refuse("the arms answered different requests, so there is nothing they both cover")
    if not a.cases:
        return refuse("neither arm was asked anything")

    unlike, other_first, redistributed, off, set_aside = [], [], [], [], []
    both = failed_alike = same_text = compared = ties = 0
    worst_moved = worst_score = worst_weight = 0.0
    where_moved = where_score = ""
    for mine, theirs in zip(a.cases, b.cases, strict=True):
        at = {"model": mine.model, "reactants": mine.reactants}
        if (mine.products is None) != (theirs.products is None):
            unlike.append({**at, a.arm: mine.failed or "answered", b.arm: theirs.failed or "answered"})
            continue
        if mine.products is None or theirs.products is None:
            failed_alike += 1
            continue
        both += 1
        if mine.named == theirs.named:
            same_text += 1
        if mine.named[:1] != theirs.named[:1]:
            if tied(mine.products, theirs.products) and tied(theirs.products, mine.products):
                ties += 1
            else:
                other_first.append({**at, a.arm: mine.named[:1], b.arm: theirs.named[:1]})
        gap = moved(mine.products, theirs.products)
        if gap > worst_moved:
            worst_moved, where_moved = gap, f"{mine.model} {mine.reactants}"
        cut = mine.cut_in_a_tie or theirs.cut_in_a_tie
        if gap > moved_tolerance and cut:
            set_aside.append({**at, "moved": gap, "cut": cut})
        elif gap > moved_tolerance:
            only = lambda x, y: sorted(set(x.named) - set(y.named))[:3]  # noqa: E731
            redistributed.append({**at, "moved": gap, f"only {a.arm}": only(mine, theirs), f"only {b.arm}": only(theirs, mine)})
        right = {one["outcome"]["smiles"]: one for one in theirs.products}
        for one in mine.products:
            other = right.get(one["outcome"]["smiles"])
            if other is None:
                continue
            compared += 1
            score_gap = abs(one["score"] - other["score"])
            weight_gap = abs(one["mol_wt"] - other["mol_wt"])
            if score_gap > worst_score:
                worst_score, where_score = score_gap, f"{mine.model} {mine.reactants}"
            worst_weight = max(worst_weight, weight_gap)
            wide = max(score_tolerance, SCORE_RELATIVE * max(abs(one["score"]), abs(other["score"])))
            if score_gap > wide or weight_gap > weight_tolerance:
                off.append({**at, "product": one["outcome"]["smiles"], "score": [one["score"], other["score"]],
                            "mol_wt": [one["mol_wt"], other["mol_wt"]]})

    stats.update({
        "both_answered": both, "both_failed": failed_alike, "same_text": same_text, "first_tied": ties,
        "worst_moved": worst_moved, "worst_moved_at": where_moved,
        "worst_score": worst_score, "worst_score_at": where_score, "worst_weight": worst_weight,
        "products_compared": compared,
        "cut_in_a_tie": set_aside,
    })

    judgements = [
        claim("answered", predictions["answered"], "refuted" if unlike else "confirmed",
              f"one arm answered where the other failed, for {len(unlike)} request(s)" if unlike
              else f"{both} answered by both and {failed_alike} failed by both", unlike),
    ]
    # Two arms that both failed everything agree about nothing a chemist asked.
    empty = "neither arm answered a request, so there were no products to agree about"
    judgements.append(
        claim("first", predictions["first"], "undecided", empty) if not both else
        claim("first", predictions["first"], "refuted" if other_first else "confirmed",
              f"{len(other_first)} of {both} requests rank another product first" if other_first
              else f"{both} requests; {same_text} of them the same list throughout, and {ties} a tie for first taken "
                   "the other way round", other_first))
    judgements.append(
        claim("distribution", predictions["distribution"], "undecided", empty) if not both else
        claim("distribution", predictions["distribution"], "refuted" if redistributed else "confirmed",
              f"{len(redistributed)} of {both} requests moved more" if redistributed
              else f"{both} requests; the most moved was {worst_moved:.3g}"
                   + (f", in one of {len(set_aside)} set aside because a cut fell in a tie" if set_aside else ""), redistributed))
    judgements.append(
        claim("numbers", predictions["numbers"], "undecided", "no product was named by both arms, so no number was compared")
        if not compared else
        claim("numbers", predictions["numbers"], "refuted" if off else "confirmed",
              f"{len(off)} of {compared} past tolerance" if off else
              f"{compared} compared; worst score {worst_score:.3g} ({score_tolerance:g} allowed), "
              f"worst weight {worst_weight:.3g} ({weight_tolerance:g} allowed)", off))
    return Comparison(names, len(a.cases), judgements, stats)
