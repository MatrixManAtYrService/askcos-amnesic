"""What "the same conditions" means.

The condition recommender answers a reaction with a ranked list of
conditions: a temperature, solvents, reagents and a catalyst each, the
solvents' EHS score, whether that score is the best of the list, and how
likely the network holds the combination to be. Two kinds of thing are in
that, and they are judged apart:

- **What is named, and in what order, is a decision.** The network gives
  five probability vectors in turn and upstream follows the two, three, one,
  three and one most likely of them; then it ranks the eighteen combinations
  by the product of their probabilities. Each of those is a comparison of
  two floats, so two arms a rounding apart can name another reagent or put
  two conditions the other way round. That is a difference a chemist would
  see, and it is claimed exactly: the names, the solvent score and the mark
  on the best, position for position.
- **The temperature and the score are sums.** f32 sums that TensorFlow
  takes through Eigen in its own order, and the port in the order of its
  inputs. They are held to a tolerance, where the names agree.

A reaction neither arm could answer is agreed about too: upstream's route
raises on a string that is not `reactants>agents>product`, on a side RDKit
cannot read, and where two combinations score exactly alike, and its
service answers 500. That it failed is compared; its words are not.

Reported and not claimed: how close the nearest two scores of one answer
came. It is the room the ranking had. Where it is far wider than the
arms' own difference, the order agreed because nothing put it in doubt.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from ferment.flow.predict import Judgement, Verdict, overall
from pydantic import BaseModel

#: Relative, on a score: the port is 2.5e-5 from a float32 transcription of
#: upstream's arithmetic over 60 reactions (`nix/weights/convert_context.py`).
SCORE_TOLERANCE = 2e-4
#: Degrees. The same probes: 1.2e-4.
TEMPERATURE_TOLERANCE = 1e-2

#: Upstream's own arguments, from `smiles_to_fp` and the model's first input.
UPSTREAM_FP = {"fp_len": 16384, "fp_radius": 2, "use_chirality": True, "use_features": False}

SHOWN = 20


class Case(BaseModel):
    """One reaction, as the arm that recorded it answered it.

    `uncleaned` is `/condition_uncleaned`'s `{conditions, scores}` and
    `cleaned` is `/condition_cleaned`'s list; each is None where the route
    failed, and `failed` then says how."""

    reaction: str
    uncleaned: dict[str, Any] | None = None
    cleaned: list[Any] | None = None
    failed: dict[str, str] = {}


class Recording(BaseModel):
    arm: str
    n_conditions: int
    fp_len: int = UPSTREAM_FP["fp_len"]
    fp_radius: int = UPSTREAM_FP["fp_radius"]
    use_chirality: bool = UPSTREAM_FP["use_chirality"]
    use_features: bool = UPSTREAM_FP["use_features"]
    cases: list[Case]

    @property
    def answered(self) -> int:
        return sum(1 for case in self.cases if case.uncleaned is not None)

    @property
    def margin(self) -> float | None:
        """The least relative gap between two adjacent scores of one answer."""
        least = None
        for case in self.cases:
            scores = (case.uncleaned or {}).get("scores") or []
            for higher, lower in zip(scores, scores[1:], strict=False):
                gap = (higher - lower) / higher if higher else 0.0
                least = gap if least is None else min(least, gap)
        return least


def from_port(read: dict[str, Any], arm: str = "tab") -> Recording:
    """`nix/context_recommender/run.mjs`'s file as a recording."""
    cases = []
    for one in read["cases"]:
        failed = {
            route: one[route]["failed"] for route in ("uncleaned", "cleaned") if "failed" in one[route]
        }
        cases.append(
            Case(
                reaction=one["reaction"],
                uncleaned=one["uncleaned"].get("result"),
                cleaned=one["cleaned"].get("result"),
                failed=failed,
            )
        )
    return Recording(
        arm=arm,
        n_conditions=read["n_conditions"],
        fp_len=read["fp_len"],
        fp_radius=read["fp_radius"],
        use_chirality=read["use_chirality"],
        use_features=read["use_features"],
        cases=cases,
    )


def named(condition: list[Any]) -> list[Any]:
    """The part of a condition that is a decision: everything but its
    temperature, which is first in both routes' answers."""
    return list(condition[1:])


@dataclasses.dataclass(frozen=True)
class Comparison:
    arms: tuple[str, str]
    reactions: int
    judgements: list[Judgement]
    stats: dict[str, Any]

    @property
    def verdict(self) -> Verdict:
        return overall(self.judgements)

    def as_json(self) -> dict[str, Any]:
        return {
            "arms": list(self.arms),
            "reactions": self.reactions,
            "verdict": self.verdict,
            "stats": self.stats,
            "claims": [j.model_dump() for j in self.judgements],
        }


CLAIMS = ("answered", "conditions", "cleaned", "numbers")


def judge(
    a: Recording,
    b: Recording,
    *,
    score_tolerance: float = SCORE_TOLERANCE,
    temperature_tolerance: float = TEMPERATURE_TOLERANCE,
) -> Comparison:
    """Judge two recordings of the condition recommender against each other."""
    names = (a.arm, b.arm)
    stats: dict[str, Any] = {
        "reactions": {a.arm: len(a.cases), b.arm: len(b.cases)},
        "answered": {a.arm: a.answered, b.arm: b.answered},
        "margin": {a.arm: a.margin, b.arm: b.margin},
        "n_conditions": a.n_conditions,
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
        "answered": "answered: every reaction answered or failed alike",
        "conditions": "conditions: the same named, scored for their solvents and marked, in the same order",
        "cleaned": "cleaned: the other route names the same, in the same order",
        "numbers": "numbers: every temperature and score within tolerance",
    }

    def refuse(why: str) -> Comparison:
        return Comparison(
            names, 0, [claim(lens, predictions[lens], "undecided", why) for lens in CLAIMS], stats
        )

    if [case.reaction for case in a.cases] != [case.reaction for case in b.cases]:
        return refuse("the arms answered different corpora, so there is nothing they both cover")
    if a.n_conditions != b.n_conditions:
        return refuse(f"the arms were asked for {a.n_conditions} and {b.n_conditions} conditions")
    wrong = [
        f"{field}: {getattr(arm, field)!r} in {arm.arm}, upstream's is {value!r}"
        for arm in (a, b)
        for field, value in UPSTREAM_FP.items()
        if getattr(arm, field) != value
    ]
    if wrong:
        return refuse("an arm's fingerprint is not upstream's (" + "; ".join(wrong) + ")")
    if not a.cases:
        return refuse("neither arm was asked anything")

    unlike, misnamed, miscleaned, moved = [], [], [], []
    compared = worst_score = worst_temperature = 0.0
    where_score = where_temperature = ""
    for mine, theirs in zip(a.cases, b.cases, strict=True):
        for route in ("uncleaned", "cleaned"):
            if (getattr(mine, route) is None) != (getattr(theirs, route) is None):
                unlike.append({"reaction": mine.reaction, "route": route,
                               a.arm: mine.failed.get(route, "answered"), b.arm: theirs.failed.get(route, "answered")})
        if mine.uncleaned is not None and theirs.uncleaned is not None:
            left, right = mine.uncleaned["conditions"], theirs.uncleaned["conditions"]
            if [named(c) for c in left] != [named(c) for c in right]:
                at = next((i for i, (x, y) in enumerate(zip(left, right, strict=False)) if named(x) != named(y)),
                          min(len(left), len(right)))
                misnamed.append({"reaction": mine.reaction, "position": at,
                                 a.arm: named(left[at]) if at < len(left) else None,
                                 b.arm: named(right[at]) if at < len(right) else None})
            else:
                pairs = [(x[0], y[0], "temperature") for x, y in zip(left, right, strict=True)]
                pairs += [(x, y, "score") for x, y in
                          zip(mine.uncleaned.get("scores") or [], theirs.uncleaned.get("scores") or [], strict=True)]
                for x, y, kind in pairs:
                    compared += 1
                    if kind == "score":
                        gap = abs(x - y) / max(abs(x), abs(y)) if x or y else 0.0
                        if gap > worst_score:
                            worst_score, where_score = gap, mine.reaction
                        if gap > score_tolerance:
                            moved.append({"reaction": mine.reaction, "score": [x, y]})
                    else:
                        gap = abs(x - y)
                        if gap > worst_temperature:
                            worst_temperature, where_temperature = gap, mine.reaction
                        if gap > temperature_tolerance:
                            moved.append({"reaction": mine.reaction, "temperature": [x, y]})
        if mine.cleaned is not None and theirs.cleaned is not None:
            if [named(c) for c in mine.cleaned] != [named(c) for c in theirs.cleaned]:
                miscleaned.append({"reaction": mine.reaction})

    both = sum(1 for x, y in zip(a.cases, b.cases, strict=True) if x.uncleaned is not None and y.uncleaned is not None)
    both_cleaned = sum(1 for x, y in zip(a.cases, b.cases, strict=True) if x.cleaned is not None and y.cleaned is not None)
    failed_alike = sum(1 for x, y in zip(a.cases, b.cases, strict=True) if x.uncleaned is None and y.uncleaned is None)
    stats.update({
        "both_answered": both, "both_failed": failed_alike,
        "worst_score": worst_score, "worst_score_at": where_score,
        "worst_temperature": worst_temperature, "worst_temperature_at": where_temperature,
        "numbers_compared": int(compared),
    })

    judgements = [
        claim("answered", predictions["answered"], "refuted" if unlike else "confirmed",
              f"one arm answered where the other failed, for {len(unlike)} route(s) of a reaction" if unlike
              else f"{both} answered by both and {failed_alike} failed by both", unlike),
    ]
    # Two arms that both failed everything agree about nothing a chemist asked.
    empty = "neither arm answered a reaction, so there were no conditions to agree about"
    judgements.append(
        claim("conditions", predictions["conditions"], "undecided", empty) if not both else
        claim("conditions", predictions["conditions"], "refuted" if misnamed else "confirmed",
              f"{len(misnamed)} of {both} reactions name another condition somewhere" if misnamed
              else f"{both} reactions, {a.n_conditions} conditions asked of each", misnamed))
    judgements.append(
        claim("cleaned", predictions["cleaned"], "undecided", empty) if not both_cleaned else
        claim("cleaned", predictions["cleaned"], "refuted" if miscleaned else "confirmed",
              f"{len(miscleaned)} of {both_cleaned} reactions differ" if miscleaned else f"{both_cleaned} reactions", miscleaned))
    judgements.append(
        claim("numbers", predictions["numbers"], "undecided", "no reaction's conditions were named alike, so no number was compared")
        if not compared else
        claim("numbers", predictions["numbers"], "refuted" if moved else "confirmed",
              f"{len(moved)} of {int(compared)} past tolerance" if moved else
              f"{int(compared)} compared; worst score {worst_score:.3g} (relative, {score_tolerance:g} allowed), "
              f"worst temperature {worst_temperature:.3g} degrees ({temperature_tolerance:g} allowed)", moved))
    return Comparison(names, len(a.cases), judgements, stats)
