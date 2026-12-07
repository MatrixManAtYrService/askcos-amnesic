"""The port expanding live, against upstream expanding live.

Every comparison before this one isolated a component: the model against the
model with the same fingerprint, the orchestration against the orchestration
over one recording of its callees. That is how a difference gets a name. It
is also how a system can pass every test and not work, because nothing has
yet run the pieces *on each other's output* — the port's templates applied by
the port's chemistry, filtered by the port's filter, priced by the port's
catalogue.

Here each arm expands the corpus with its own everything, and each leaves two
files: its answers, and the recording of what its callees said
(`callees.jsonl`, the same shape from `nix/golden/record_expand_one.py` and
from `nix/live/expand.mjs`). Two recordings of the same questions can be laid
side by side, so this judges in two layers:

**The leaves, answer for answer.** For every question both arms' callees were
asked — canonicalise this, price this, how plausible is this reaction — are
the answers the same, or within the bound that component's own page states?
Only over questions *both* were asked: what one arm never asked is the next
layer's business.

**The expansion.** Which precursors survived, and in what order.

What may differ, and is counted rather than hidden:

- **The tail of the retro model's answer.** Truncation by cumulative
  probability is a knife edge (PLAN.md, "What phase 2 found"), so the last
  template can be in one arm and out of the other on rounding. A result one
  arm lacks is allowed only if its score is at or below the lowest score the
  other arm kept; anything higher is a template one arm lost.
- **Order among precursors the reference scores exactly equal.**
  `rdchiral_cpp` gathers one template's outcomes in a `std::unordered_set`,
  so they arrive in whatever order that C++ library's string hash gives:
  libstdc++ in upstream's build, libc++ in the port's WASM. Outcomes of one
  template share a model score, and isomers share a numerator, so they tie on
  `precursor_score` and the stable sort keeps the arrival order. The claim is
  that nothing else is reordered: any swapped pair whose reference scores
  differ at all refutes it.

`undecided` wherever a claim could not have failed: no shared questions, no
plausibility on each side of the threshold, no molecule with a price.
"""

from __future__ import annotations

import dataclasses
import json
import math
from collections import Counter
from pathlib import Path
from typing import Any

from ferment.flow.predict import Judgement, Verdict, overall

from askcos_verify import expansions, plausibility

#: `retro_template_relevance`'s stated bound against the service
#: (docs/equivalence/retro_template_relevance.md).
RETRO_TOLERANCE = 1e-4
#: The same bound for a set whose conversion was measured wider. The ONNX
#: graph differs from the TorchScript one by 6.3e-5 on logits for
#: `bkms_metabolic` and 9.2e-4 for `pistachio`, whose last layer has 27 times
#: the outputs to sum over; run 81 measured 5.2e-4 on scores
#: (docs/equivalence/pistachio.md). A set not named here is held to
#: `RETRO_TOLERANCE`.
RETRO_TOLERANCES = {"pistachio": 1e-3}


def retro_tolerance(model: str) -> float:
    return RETRO_TOLERANCES.get(model, RETRO_TOLERANCE)

#: `fast_filter`'s measured 3.9e-6, with room (docs/equivalence/fast_filter.md).
PLAUSIBILITY_TOLERANCE = 1e-4
#: `scscore`'s measured 5.2e-7, with room (docs/equivalence/scscore.md).
SCSCORE_TOLERANCE = 1e-5
#: Arithmetic both arms do over the same integers and prices.
EXACT = 1e-9

Callees = dict[str, dict[str, Any]]


def read_callees(path: Path | str) -> Callees:
    """`callees.jsonl` by molecule. A molecule whose arm recorded nothing is
    left out: it has no answers to compare, and the answers file says why."""
    out: Callees = {}
    for line in Path(path).read_text().splitlines():
        if not line.strip():
            continue
        request = json.loads(line)
        if request.get("recording"):
            out[request["smiles"]] = request["recording"]
    return out


@dataclasses.dataclass
class Leaf:
    """One kind of callee, over the questions both arms asked it."""

    kind: str
    shared: int = 0
    only: dict[str, int] = dataclasses.field(default_factory=dict)
    differing: int = 0
    worst: float = 0.0
    where: str | None = None
    allowed: int = 0
    notes: list[str] = dataclasses.field(default_factory=list)

    def differ(self, delta: float, where: str, *, beyond: bool) -> None:
        if delta > self.worst:
            self.worst, self.where = delta, where
        if beyond:
            self.differing += 1
            if len(self.notes) < 5:
                self.notes.append(f"{where} (by {delta:.3g})")

    def as_json(self) -> dict[str, Any]:
        # An answer one arm lacks differs "by infinity", which JSON cannot
        # carry: a report holding one could be written and never read back.
        found = dataclasses.asdict(self)
        if not math.isfinite(self.worst):
            found["worst"] = None
        return found


def _relative(a: float, b: float) -> float:
    return abs(a - b) / max(1.0, abs(a), abs(b))


def _shared(leaf: Leaf, arms: tuple[str, str], a: dict[str, Any], b: dict[str, Any]) -> list[str]:
    keys = [key for key in a if key in b]
    leaf.shared += len(keys)
    leaf.only[arms[0]] = leaf.only.get(arms[0], 0) + len(a) - len(keys)
    leaf.only[arms[1]] = leaf.only.get(arms[1], 0) + len(b) - len(keys)
    return keys


def _retro(
    leaf: Leaf,
    arms: tuple[str, str],
    smiles: str,
    a: list[dict] | None,
    b: list[dict] | None,
    tolerance: float,
) -> set[str]:
    """Compare one retro answer. Returns the raw outcomes allowed as tail."""
    if a is None or b is None:
        if a is not b:
            # Asked of both and answered by one: a compared question, or a
            # backend that failed everywhere would leave the claim undecided.
            leaf.shared += 1
            leaf.differ(math.inf, f"{smiles}: the backend answered one arm only", beyond=True)
        return set()
    mine: dict[str, list[float]] = {}
    theirs: dict[str, list[float]] = {}
    for held, results in ((mine, a), (theirs, b)):
        for result in results:
            held.setdefault(result["outcome"], []).append(float(result["model_score"]))
    floors = {
        arms[0]: min((s for scores in mine.values() for s in scores), default=0.0),
        arms[1]: min((s for scores in theirs.values() for s in scores), default=0.0),
    }
    tail: set[str] = set()
    for outcome in mine.keys() | theirs.keys():
        x = sorted(mine.get(outcome, []), reverse=True)
        y = sorted(theirs.get(outcome, []), reverse=True)
        for p, q in zip(x, y, strict=False):
            leaf.shared += 1
            delta = abs(p - q)
            leaf.differ(delta, f"{smiles} -> {outcome}", beyond=delta > tolerance)
        # What one arm has more of: allowed only at or below the other's floor.
        for extra, has, lacks in ((x[len(y) :], arms[0], arms[1]), (y[len(x) :], arms[1], arms[0])):
            for score in extra:
                leaf.only[has] = leaf.only.get(has, 0) + 1
                if score <= floors[lacks] + tolerance:
                    leaf.allowed += 1
                    tail.add(outcome)
                else:
                    leaf.differ(
                        score,
                        f"{smiles} -> {outcome}: only {has} has it, scored {score:.4g} "
                        f"where {lacks} kept down to {floors[lacks]:.4g}",
                        beyond=True,
                    )
    return tail


def leaves(
    a: Callees,
    b: Callees,
    arms: tuple[str, str],
    *,
    threshold: float,
    retro: float = RETRO_TOLERANCE,
    plaus: float = PLAUSIBILITY_TOLERANCE,
    scscore: float = SCSCORE_TOLERANCE,
) -> tuple[dict[str, Leaf], dict[str, set[str]], dict[str, int]]:
    """Every callee, over the questions both arms asked.

    Also returns, per molecule, the canonical precursors that came only from
    an allowed retro tail — the expansion layer excuses exactly those — and
    how the shared plausibilities fall about the threshold.
    """
    out = {
        kind: Leaf(kind)
        for kind in ("canonical", "retro", "plausibility", "scscore", "price", "properties")
    }
    excused: dict[str, set[str]] = {}
    sides = Counter()
    for smiles in a:
        if smiles not in b:
            continue
        mine, theirs = a[smiles], b[smiles]

        leaf = out["canonical"]
        for key in _shared(leaf, arms, mine["canonical"], theirs["canonical"]):
            if mine["canonical"][key] != theirs["canonical"][key]:
                leaf.differ(
                    1.0,
                    f"{key}: {mine['canonical'][key]!r} against {theirs['canonical'][key]!r}",
                    beyond=True,
                )

        tail: set[str] = set()
        for key in mine["retro"].keys() & theirs["retro"].keys():
            tail |= _retro(
                out["retro"], arms, smiles, mine["retro"][key], theirs["retro"][key], retro
            )
        canonical = {**mine["canonical"], **theirs["canonical"]}
        excused[smiles] = {canonical[raw] for raw in tail if canonical.get(raw)}

        leaf = out["plausibility"]
        for key in _shared(leaf, arms, mine["plausibility"], theirs["plausibility"]):
            p, q = mine["plausibility"][key], theirs["plausibility"][key]
            kept = plausibility.keeps(p, threshold), plausibility.keeps(q, threshold)
            sides["kept" if kept[0] else "rejected"] += 1
            delta = abs(p - q)
            if kept[0] != kept[1]:
                leaf.differ(delta, f"{key}: kept by one arm only ({p:.6f}, {q:.6f})", beyond=True)
            else:
                leaf.differ(delta, key, beyond=delta > plaus)

        leaf = out["scscore"]
        for key in _shared(leaf, arms, mine["scscore"], theirs["scscore"]):
            delta = abs(mine["scscore"][key] - theirs["scscore"][key])
            leaf.differ(delta, key, beyond=delta > scscore)

        leaf = out["price"]
        for key in _shared(leaf, arms, mine["price"], theirs["price"]):
            p, q = mine["price"][key]["ppg"], theirs["price"][key]["ppg"]
            sides["priced" if p else "unpriced"] += 1
            leaf.differ(abs(p - q), key, beyond=p != q)

        leaf = out["properties"]
        for field in ("rms_molwt", "num_rings", "shape"):
            for key in _shared(leaf, arms, mine[field], theirs[field]):
                p, q = mine[field][key], theirs[field][key]
                if field == "rms_molwt":
                    delta = _relative(p, q)
                    leaf.differ(delta, f"{field} {key}", beyond=delta > EXACT)
                elif p != q:
                    leaf.differ(1.0, f"{field} {key}: {p!r} against {q!r}", beyond=True)
    return out, excused, dict(sides)


@dataclasses.dataclass
class Report:
    arms: tuple[str, str]
    judgements: list[Judgement]
    leaves: dict[str, Any]
    expansion: dict[str, Any]

    @property
    def verdict(self) -> Verdict:
        return overall(self.judgements)

    def as_json(self) -> dict[str, Any]:
        return {
            "arms": list(self.arms),
            "verdict": self.verdict,
            "claims": [j.model_dump() for j in self.judgements],
            "leaves": self.leaves,
            "expansion": self.expansion,
        }


def _leaf_claim(leaf: Leaf, arms: tuple[str, str], bound: str, vacuous: str | None) -> Judgement:
    prediction = f"{leaf.kind}: {bound} in {arms[0]} and {arms[1]}, over what both were asked"
    if leaf.shared == 0:
        verdict, why = "undecided", "no question was asked of both arms"
    elif leaf.differing:
        verdict = "refuted"
        why = f"{leaf.differing} of {leaf.shared} differ: " + "; ".join(leaf.notes)
    elif vacuous:
        verdict, why = "undecided", vacuous
    else:
        verdict = "confirmed"
        why = f"{leaf.shared} compared, worst {leaf.worst:.3g}"
        if leaf.allowed:
            why += f"; {leaf.allowed} result(s) at the tail of one arm's answer set aside"
    return Judgement(
        prediction=prediction, lens=leaf.kind, arms=list(arms), verdict=verdict, why=why
    )


def judge(
    a: expansions.Recording,
    b: expansions.Recording,
    a_callees: Callees,
    b_callees: Callees,
    *,
    retro: float = RETRO_TOLERANCE,
) -> Report:
    """Judge two arms that each expanded the corpus with their own services.

    `a` is the reference. Options must agree; the callee digests need not and
    will not, which is the difference between this and
    `compare.judge_expansions`.
    """
    arms = (a.arm, b.arm)
    if a.options != b.options:
        why = f"the arms were asked different questions: {a.options!r} against {b.options!r}"
        return Report(
            arms,
            [
                Judgement(
                    prediction="the same expansions",
                    lens="options",
                    arms=list(arms),
                    verdict="undecided",
                    why=why,
                )
            ],
            {},
            {},
        )
    threshold = a.options.filter_threshold
    found, excused, sides = leaves(a_callees, b_callees, arms, threshold=threshold, retro=retro)

    claims = [
        _leaf_claim(found["canonical"], arms, "the same canonical SMILES", None),
        _leaf_claim(found["retro"], arms, f"the same results with scores within {retro:g}", None),
        _leaf_claim(
            found["plausibility"],
            arms,
            f"within {PLAUSIBILITY_TOLERANCE:g} and on the same side of {threshold:g}",
            None
            if sides.get("kept") and sides.get("rejected")
            else "no reaction on each side of the threshold, so the same verdict was the only one on offer",
        ),
        _leaf_claim(found["scscore"], arms, f"within {SCSCORE_TOLERANCE:g}", None),
        _leaf_claim(
            found["price"],
            arms,
            "the same price",
            None
            if sides.get("priced")
            else "nothing both arms priced is for sale, so every price was the same zero",
        ),
        _leaf_claim(found["properties"], arms, "the same weights, ring counts and shapes", None),
    ]

    # -- the expansion ----------------------------------------------------------
    molecules = expansions.covered(a, b)
    mine, theirs = a.by_smiles(), b.by_smiles()
    same_set = same_order = reordered = 0
    unexplained: list[str] = []
    excused_count = 0
    widest_gap, widest_where = 0.0, None
    numerators = Leaf("numerators")
    model = Leaf("model_scores")
    live_outcomes = 0
    for smiles in molecules:
        x = {o.outcome: o for o in mine[smiles].outcomes}
        y = {o.outcome: o for o in theirs[smiles].outcomes}
        live_outcomes += len(x.keys() & y.keys())
        allowed = excused.get(smiles, set())
        one_sided = x.keys() ^ y.keys()
        excused_count += len(one_sided & allowed)
        loose = sorted(one_sided - allowed)
        if loose:
            for outcome in loose[:3]:
                held = arms[0] if outcome in x else arms[1]
                if len(unexplained) < 8:
                    unexplained.append(f"{smiles} -> {outcome} (only in {held})")
            if len(loose) > 3 and len(unexplained) < 8:
                unexplained.append(f"{smiles}: and {len(loose) - 3} more")
        else:
            same_set += 1
        shared = [o for o in x if o in y]
        for outcome in shared:
            p, q = x[outcome], y[outcome]
            delta = abs(p.average_model_score - q.average_model_score)
            # A sum over contributors, so the bound is per contributor.
            model.shared += 1
            model.differ(
                delta, f"{smiles} -> {outcome}", beyond=delta > retro * max(1, len(p.ranks))
            )
            if math.isfinite(p.precursor_score) and math.isfinite(q.precursor_score):
                k = _relative(
                    p.precursor_score * p.average_model_score,
                    q.precursor_score * q.average_model_score,
                )
                numerators.shared += 1
                numerators.differ(k, f"{smiles} -> {outcome}", beyond=k > 1e-6)
        order_a = [o for o in x if o in y]
        order_b = [o for o in y if o in x]
        if order_a == order_b:
            same_order += 1
        else:
            reordered += 1
            place = {outcome: i for i, outcome in enumerate(order_b)}
            for i, first in enumerate(order_a):
                for second in order_a[i + 1 :]:
                    if place[first] > place[second]:
                        gap = _relative(x[first].precursor_score, x[second].precursor_score)
                        if gap > widest_gap:
                            widest_gap, widest_where = gap, f"{smiles}: {first} / {second}"

    def expansion_claim(name: str, prediction: str, verdict: Verdict, why: str) -> Judgement:
        return Judgement(
            prediction=prediction, lens=name, arms=list(arms), verdict=verdict, why=why
        )

    usable = [s for s in molecules if mine[s].outcomes or theirs[s].outcomes]
    # What the reference expanded and the other arm would not. Not "nobody's
    # disagreement", as it is when both replay one recording: here each arm
    # had every chance, so a molecule only one could expand is a finding.
    lost = [
        e.smiles
        for e in b.expansions
        if not e.usable and e.smiles in mine and mine[e.smiles].usable
    ]
    if lost:
        claims.append(
            expansion_claim(
                "precursors",
                "the same precursors survive",
                "refuted",
                f"{arms[1]} did not expand {len(lost)} molecule(s) that {arms[0]} did: "
                + "; ".join(f"{s} ({theirs[s].refused or 'incomplete'})" for s in lost[:5]),
            )
        )
    elif not molecules:
        nothing = "no molecule was expanded usably by both arms"
        claims.append(
            expansion_claim("precursors", "the same precursors survive", "undecided", nothing)
        )
    elif not usable:
        claims.append(
            expansion_claim(
                "precursors",
                "the same precursors survive",
                "undecided",
                "every expansion is a dead end in both arms, which a filter outage would also produce",
            )
        )
    elif unexplained:
        claims.append(
            expansion_claim(
                "precursors",
                "the same precursors survive",
                "refuted",
                f"{len(molecules) - same_set} of {len(molecules)} molecule(s) differ beyond the retro tail: "
                + "; ".join(unexplained),
            )
        )
    else:
        why = f"{len(molecules)} molecule(s), {live_outcomes} precursor set(s) in both"
        if excused_count:
            why += f"; {excused_count} set aside as the tail of one arm's retro answer"
        claims.append(
            expansion_claim("precursors", "the same precursors survive", "confirmed", why)
        )

    claims.append(
        _leaf_claim(
            model,
            arms,
            f"each precursor's model score within {retro:g} per contributing template",
            None,
        )
    )
    claims.append(
        _leaf_claim(numerators, arms, "the rerank's numerator (prices and shapes) the same", None)
    )
    # rdchiral_cpp gathers one template's outcomes in a hash set, so the order
    # they arrive in belongs to the C++ library it was built with, and the
    # stable sort carries that order through wherever the scores tie exactly.
    # Those are the only reorderings a faithful arm may show.
    order = "the same order, except among precursors the reference scores exactly equal"
    if not molecules:
        claims.append(expansion_claim("order", order, "undecided", "nothing was compared"))
    elif widest_gap > 0:
        claims.append(
            expansion_claim(
                "order",
                order,
                "refuted",
                f"a pair {widest_gap:.3g} apart (relative) changed places at {widest_where}",
            )
        )
    else:
        claims.append(
            expansion_claim(
                "order",
                order,
                "confirmed",
                f"{same_order} of {len(molecules)} molecule(s) in the same order; "
                f"{reordered} reordered, every swapped pair an exact tie",
            )
        )

    return Report(
        arms,
        claims,
        {kind: leaf.as_json() for kind, leaf in found.items()} | {"about_threshold": sides},
        {
            "molecules": {arms[0]: len(a.expansions), arms[1]: len(b.expansions)},
            "compared": len(molecules),
            "outcomes": {arms[0]: a.outcomes, arms[1]: b.outcomes},
            "dead_ends": {arms[0]: a.dead_ends, arms[1]: b.dead_ends},
            "refused": {arms[0]: a.refused, arms[1]: b.refused},
            "same_precursors": same_set,
            "excused_at_the_retro_tail": excused_count,
            # Reported, not claimed: see the module docstring.
            "same_order": same_order,
            "reordered": reordered,
            "widest_score_gap_reordered": widest_gap,
            "widest_score_gap_where": widest_where,
            "model_scores": model.as_json(),
            "numerators": numerators.as_json(),
        },
    )
