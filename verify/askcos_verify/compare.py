"""The claims a verification run makes, and how it judges them.

`lenses` says what "the same answer" means; this says what is *predicted* and
in what order, so that a refutation is informative rather than a pile of
differences:

1. **The arms were asked the same question** (`ModelInput`). If they were not,
   nothing further is worth judging, so the answer claims come back
   `undecided` with that as the reason instead of reporting consequences as
   findings. This is `ferment.flow.predict.Same(..., on_refuted=Stop)`'s idea,
   kept without the structure machinery that carries it.
2. **The arms gave the same answer** (`Answers`): same applied templates in
   rank order, each with the same precursor set. Each arm is first narrowed to
   the answers the cumulative-probability cut cannot have removed (`cut`),
   when the logits to decide that are to hand; how many were set aside is part
   of the result, and a run without logits says the rule went unapplied rather
   than quietly reporting a rounding difference as a finding.
3. **No score moved further than the tolerance** (`score_deltas`), judged only
   when both recordings carry scores. Upstream's does and the candidate's does
   not, so between those two arms there is no claim to make — and a claim
   nobody can decide reported as `undecided` on every run is noise, not rigour.

Rank numbers are reported and never predicted: a template's rank counts the
unapplied templates above it, so a rank that moves while every answer stays
put is a fact about the backend's arithmetic (`lenses.Ranks`).

Each claim becomes a `ferment.flow.predict.Judgement`, the same record the
structured experiments produce, so a report reads the same whichever way the
run was driven, and `overall` combines them the same way.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Protocol

from ferment.flow.predict import Judgement, Verdict, overall
from ferment.lab.lens import Changed, Delta, Lens, OnlyIn, as_json, diff, observe

from askcos_verify import complexity, expansions, lenses, plausibility, pricer, trees
from askcos_verify import cut as cut_mod
from askcos_verify.lenses import SCORE_TOLERANCE, Recording

#: Any recording a lens in this module reads. A lens knows which kind it takes;
#: the helpers below only need the pair to be of that kind, which is why they
#: take the union rather than one of them. `pricer.Recording` was missing from
#: it for as long as the list was written out four times.
AnyRecording = (
    Recording
    | trees.Recording
    | complexity.Recording
    | plausibility.Recording
    | pricer.Recording
    | expansions.Recording
)

# Differences listed in a report. The whole count is always reported; this
# bounds what is quoted, because a run where the arms disagree about
# everything would otherwise write a recording-sized report.
SHOWN = 200


@dataclasses.dataclass(frozen=True)
class Comparison:
    """What one comparison of two arms found: its claims, and the facts that
    are reported without being claimed."""

    arms: tuple[str, str]
    compared: int  # Molecules both arms answered.
    judgements: list[Judgement]
    rank_differences: int
    scores: dict[str, Any] | None  # score_deltas' summary, when both arms have scores.
    boundary_only: bool  # Every answer difference is a trailing answer: see `_why_answers`.
    cut: dict[str, Any] | None = None  # What the cumulative-probability cut set aside, per arm.

    @property
    def verdict(self) -> Verdict:
        return overall(self.judgements)

    def as_json(self) -> dict[str, Any]:
        return {
            "arms": list(self.arms),
            "verdict": self.verdict,
            "molecules_compared": self.compared,
            "predictions": [j.model_dump() for j in self.judgements],
            "rank_differences": self.rank_differences,
            "scores": self.scores,
            "answer_differences_all_at_the_boundary": self.boundary_only,
            "cut": self.cut,
        }


def judge(
    a: Recording,
    b: Recording,
    *,
    tolerance: float = SCORE_TOLERANCE,
    logits: Mapping[str, Sequence[float]] | None = None,
) -> Comparison:
    """Compare two arms' recordings and judge every claim this flow makes.

    Only molecules both arms answered are compared, so a run where one arm
    stopped early is not quietly judged on the molecules it happened to reach
    (`lenses.covered`); how many were compared is part of the result.

    `logits` (by corpus SMILES, from `nix run .#logits-templ-rel`) lets the
    cumulative-probability cut be applied to each arm first. Without it the
    comparison still runs, and a difference that the cut would have accounted
    for is reported as a difference — which is the right way round: the rule
    is only applied when the evidence for it is present.
    """
    names = (a.arm, b.arm)
    shared = lenses.covered(a, b)
    if not shared:
        return Comparison(names, 0, [_undecided(lenses.Answers, names,
                          "the arms share no molecule: nothing to compare")], 0, None, False)  # fmt: skip
    left, right = a.only(shared), b.only(shared)

    # The cut comes after narrowing, not before. An arm that answered more
    # molecules than the other has answers nobody will compare, and listing
    # them as "undecided" because no logits were computed for them describes a
    # comparison that was never going to happen: one run against a five-molecule
    # corpus reported seventy such molecules, twice.
    cut_report = None
    if logits is not None:
        narrowed = [cut_mod.apply(recording, logits) for recording in (left, right)]
        left, right = narrowed[0].recording, narrowed[1].recording
        cut_report = {
            "max_cum_prob": cut_mod.MAX_CUM_PROB,
            "tolerance": cut_mod.BOUNDARY_TOLERANCE,
            "set_aside": {n.recording.arm: n.set_aside for n in narrowed},
            "undecided": {n.recording.arm: list(n.undecided) for n in narrowed if n.undecided},
        }

    inputs = _deltas(lenses.ModelInput, left, right)
    judgements = [
        _same(
            lenses.ModelInput,
            names,
            inputs,
            confirmed="both arms put the same canonical SMILES and the same Morgan bits to the model",
            refuted="the arms asked the model different questions, so nothing after this is comparable",
            observed=_observed(lenses.ModelInput, left, right),
        )
    ]

    answers = _deltas(lenses.Answers, left, right)
    boundary_only = bool(answers) and all(_trailing(d, left, right) for d in answers)
    if inputs:
        judgements.append(_undecided(lenses.Answers, names,
                          "undecided: the arms were asked different questions (see model-input)"))  # fmt: skip
    else:
        judgements.append(_same(lenses.Answers, names, answers,
                          confirmed="every applied template and precursor set agrees, in rank order",
                          refuted=_why_answers(answers, boundary_only),
                          observed=_observed(lenses.Answers, left, right)))  # fmt: skip

    scores = None
    # "Does this arm record scores at all", not "does every molecule have
    # one". Two molecules of the corpus — water and hydrogen — apply no
    # templates, so they carry no scores, and asking for all of them dropped
    # the whole claim on the full corpus while keeping it on a five-molecule
    # one. `score_deltas` already compares the keys the two sides share and
    # counts what only one of them has.
    if any(case.scores for case in left.cases) and any(case.scores for case in right.cases):
        drift = lenses.score_deltas(left, right, tolerance)
        scores = {**dataclasses.asdict(drift), "tolerance": tolerance, "within": drift.within}
        judgements.append(
            Judgement(
                prediction=f"scores: no score moved by more than {tolerance:g} between "
                f"{names[0]} and {names[1]}",
                lens=lenses.Scores.name,
                arms=list(names),
                verdict="confirmed" if drift.within else "refuted",
                why=_why_scores(drift, tolerance),
                differences=len(drift.beyond) + drift.only_in_a + drift.only_in_b,
                deltas=[
                    {"smiles": s, "template": t, "delta": d} for s, t, d in drift.beyond[:SHOWN]
                ],
            )
        )

    return Comparison(
        arms=names,
        compared=len(shared),
        judgements=judgements,
        rank_differences=len(_deltas(lenses.Ranks, left, right)),
        scores=scores,
        boundary_only=boundary_only,
        cut=cut_report,
    )


def _deltas(
    lens: type[Lens[Any, Any]],
    a: AnyRecording,
    b: AnyRecording,
) -> list[Delta[Any, Any]]:
    """Every difference two recordings show through one lens, in key order.

    A lens knows which recording it reads; this only needs the pair to be the
    kind that lens takes, which is why both shapes are allowed here."""
    left, right = observe(lens(a)), observe(lens(b))  # type: ignore[call-arg]
    if left.sha256 == right.sha256:
        return []  # The hashes are what make the common case free.
    return list(diff(lens, left.entries(lens), right.entries(lens)))


def _observed(
    lens: type[Lens[Any, Any]],
    a: AnyRecording,
    b: AnyRecording,
) -> int:
    """How many entries this lens saw, across both arms.

    Zero means neither side had anything to show, and a lens with nothing to
    show cannot confirm anything — see `_same`.
    """
    left, right = observe(lens(a)), observe(lens(b))  # type: ignore[call-arg]
    return len(list(left.entries(lens))) + len(list(right.entries(lens)))


def _same(
    lens: type[Lens[Any, Any]],
    arms: tuple[str, str],
    deltas: Sequence[Delta[Any, Any]],
    *,
    confirmed: str,
    refuted: str,
    observed: int | None = None,
) -> Judgement:
    """One lens's verdict: confirmed when nothing differs, refuted when
    something does — unless the lens saw nothing at all, which is neither.

    **An empty lens is undecided, not confirmed.** Two arms that each
    enumerated no routes have equal route lists, and a claim of "the same
    routes" over two empty lists is true and worthless. Run 26 reported
    exactly that and called it evidence; run 37 did it again from the other
    direction, stopping the search at two iterations so that no complete
    route existed yet, and `routes` confirmed over `paths: 0`. The guard is
    here rather than in the experiment because every lens is exposed to it
    and the experiments are many.
    """
    if observed == 0:
        return _undecided(
            lens,
            arms,
            f"neither arm showed anything through `{lens.name}`, so there was nothing "
            "to agree about: an empty comparison confirms whatever it is asked",
        )
    return Judgement(
        prediction=f"{lens.name}: the same in {arms[0]} and {arms[1]}",
        lens=lens.name,
        arms=list(arms),
        verdict="confirmed" if not deltas else "refuted",
        why=confirmed if not deltas else refuted,
        differences=len(deltas),
        deltas=[as_json(d, arms) for d in deltas[:SHOWN]],
    )


def _undecided(lens: type[Lens[Any, Any]], arms: tuple[str, str], why: str) -> Judgement:
    return Judgement(
        prediction=f"{lens.name}: the same in {arms[0]} and {arms[1]}",
        lens=lens.name,
        arms=list(arms),
        verdict="undecided",
        why=why,
    )


def _trailing(delta: Delta[Any, Any], a: Recording, b: Recording) -> bool:
    """Is this difference an answer one arm has beyond where the other stopped?

    The service keeps templates until their scores reach a cumulative
    probability (`max_cum_prob` in modules/template_relevance), so two arms
    whose last kept score differs in the seventh decimal keep a different
    number of templates — and the difference is always the *last* one.
    `nix/checks/compare_templ_rel.mjs` trims exactly this. Saying a difference
    has that shape is not the same as proving it is one: the cumulative
    probability counts unapplied templates too, so only a run that holds the
    logits can decide it. So this labels; it does not excuse.
    """
    if not isinstance(delta, OnlyIn):
        return False
    side = a if delta.side == "a" else b
    case = side.by_smiles().get(delta.key.smiles)
    return case is not None and delta.key.position == len(case.answers) - 1


def _why_answers(deltas: Sequence[Delta[Any, Any]], boundary_only: bool) -> str:
    molecules = {getattr(d.key, "smiles", "?") for d in deltas}
    changed = sum(1 for d in deltas if isinstance(d, Changed))
    shape = (
        "every one is an answer one arm kept beyond where the other stopped, which is the shape "
        "the cumulative-probability cutoff makes (it takes the logits to confirm)"
        if boundary_only
        else f"{changed} of them are templates both arms applied and disagree about"
    )
    return f"{len(deltas)} differences across {len(molecules)} molecules; {shape}"


def _why_scores(drift: lenses.ScoreDrift, tolerance: float) -> str:
    where = (
        f" (worst at {drift.worst_at[0]}, template {drift.worst_at[1]})" if drift.worst_at else ""
    )
    inside = f"{drift.compared:,} scores compared, worst {drift.worst:.3g}{where}"
    if drift.within:
        return f"{inside}: inside {tolerance:g}"
    missing = (
        f"; {drift.only_in_a} only in the first arm, {drift.only_in_b} only in the second"
        if drift.only_in_a or drift.only_in_b
        else ""
    )
    return f"{inside}; {len(drift.beyond)} beyond {tolerance:g}{missing}"


class Judged(Protocol):
    """What `summarise` needs of a comparison: its claims, and itself as JSON.

    Stated as a protocol because there are two subjects now — one answer per
    molecule, and one tree — and a report reads the same for both."""

    judgements: list[Judgement]

    def as_json(self) -> dict[str, Any]: ...


def summarise(comparisons: Iterable[Judged]) -> dict[str, Any]:
    """One line per claim, for a report's reader, and the run's own verdict."""
    done = list(comparisons)
    return {
        "verdict": overall([j for c in done for j in c.judgements]),
        "claims": [f"{j.verdict}: {j.prediction} - {j.why}" for c in done for j in c.judgements],
        "comparisons": [c.as_json() for c in done],
    }


# -- tree search --------------------------------------------------------------
#
# The same idea applied to a different subject, and in the same order: first
# whether the two runs are comparable at all, then what they explored, then
# what they made of it.
#
# The guard that has no counterpart in template relevance is the bound. MCTS's
# loop is `while elapsed < expansion_time and not done`, so a slow machine
# ends a search wherever it had got to. Two such runs that agree are two runs
# that happened to be interrupted in the same place, which is luck, not
# evidence — so a recording the clock stopped makes every claim `undecided`
# and says which recording it was.


@dataclasses.dataclass(frozen=True)
class TreeComparison:
    arms: tuple[str, str]
    target: str | None
    judgements: list[Judgement]
    stats: dict[str, Any]
    scores: dict[str, Any] | None

    @property
    def verdict(self) -> Verdict:
        return overall(self.judgements)

    def as_json(self) -> dict[str, Any]:
        return {
            "arms": list(self.arms),
            "target": self.target,
            "verdict": self.verdict,
            "stats": self.stats,
            "scores": self.scores,
            "claims": [j.model_dump() if hasattr(j, "model_dump") else j for j in self.judgements],
        }


TREE_LENSES: tuple[type[Lens[Any, Any]], ...] = (
    trees.Explored,
    trees.Joins,
    trees.Routes,
    trees.Totals,
    trees.Asked,
)

_TREE_WHY = {
    "explored": (
        "every chemical and reaction reached, each stopped at or not, at the same price",
        "the searches reached different nodes, or stopped differently, or at another price",
    ),
    "joins": (
        "the graph's edges are the same, so the searches took the same steps",
        "the graph differs: a step one search took, the other did not",
    ),
    "routes": (
        "the same routes were enumerated, by their reactions",
        "the enumerated routes differ",
    ),
    "totals": (
        "the counts the search reports agree",
        "the search's own counts differ",
    ),
    "asked": (
        "both searches asked the expander the same questions, as often",
        "the expansions asked for differ; a cached answer or a search that "
        "never reached the expander looks like this",
    ),
}


def judge_trees(
    a: trees.Recording, b: trees.Recording, *, tolerance: float = trees.SCORE_TOLERANCE
) -> TreeComparison:
    """Judge two tree-search recordings against each other."""
    names = (a.arm, b.arm)
    target = trees.covered(a, b)
    stats = {
        "iterations": {a.arm: a.stats.iterations, b.arm: b.stats.iterations},
        "bound": {a.arm: a.bound, b.arm: b.bound},
        "chemicals": {a.arm: a.stats.chemicals, b.arm: b.stats.chemicals},
        "reactions": {a.arm: a.stats.reactions, b.arm: b.stats.reactions},
        "paths": {a.arm: a.stats.paths, b.arm: b.stats.paths},
        "seconds": {a.arm: a.stats.build_seconds, b.arm: b.stats.build_seconds},
    }
    if target is None:
        why = f"the arms searched different targets ({a.target!r} and {b.target!r})"
        return TreeComparison(names, None, [_undecided(lens, names, why) for lens in TREE_LENSES], stats, None)
    differing = trees.inputs_differ(a, b)
    if differing:
        # The whole claim this framework makes is "same inputs, same outputs".
        # Two arms given different inputs can agree or disagree and neither
        # means anything, so the comparison is not well posed and says so
        # rather than reporting luck. This matters most for the arm that does
        # not exist yet: a port run with another depth bound, or another
        # buyability list, must not be able to pass.
        why = "the arms were given different inputs (" + "; ".join(differing) + ")"
        return TreeComparison(names, target, [_undecided(lens, names, why) for lens in TREE_LENSES], stats, None)
    rushed = [r.arm for r in (a, b) if r.stopped_by_the_clock]
    if rushed:
        why = (
            f"wall-clock time ended the search in {', '.join(rushed)} "
            f"(expansion_time, not the iteration bound), so it explored what that machine "
            "managed in the time: nothing here is a function of the inputs"
        )
        return TreeComparison(names, target, [_undecided(lens, names, why) for lens in TREE_LENSES], stats, None)

    judgements = []
    for lens in TREE_LENSES:
        deltas = _deltas(lens, a, b)
        confirmed, refuted = _TREE_WHY[lens.name]
        judgements.append(
            _same(
                lens,
                names,
                deltas,
                confirmed=confirmed,
                refuted=refuted,
                observed=_observed(lens, a, b),
            )
        )
        if lens is trees.Explored and deltas:
            # The graph is what every later claim is about. Reporting the
            # consequences as findings of their own would say five things
            # happened when one did.
            judgements.extend(
                _undecided(rest, names, "the searches explored different graphs: see `explored`")
                for rest in TREE_LENSES[1:]
            )
            return TreeComparison(names, target, judgements, stats, None)

    drift = trees.score_deltas(a, b, tolerance)
    scores = {
        "compared": drift.compared,
        "worst": drift.worst,
        "where": drift.where,
        "tolerance": tolerance,
    }
    if drift.compared:
        judgements.append(
            Judgement(
                prediction=f"scores: within {tolerance} in {names[0]} and {names[1]}",
                lens="tree-scores",
                arms=list(names),
                verdict="confirmed" if drift.within else "refuted",
                why=(
                    f"{drift.compared} compared, worst {drift.worst:.3g}"
                    if drift.within
                    else f"{drift.where} moved by {drift.worst:.3g}"
                ),
                differences=0 if drift.within else 1,
            )
        )
    else:
        judgements.append(
            _undecided_scores(names, "neither recording carries a reaction score to compare")
        )
    return TreeComparison(names, target, judgements, stats, scores)


def _undecided_scores(arms: tuple[str, str], why: str) -> Judgement:
    return Judgement(
        prediction=f"scores: within tolerance in {arms[0]} and {arms[1]}",
        lens="tree-scores",
        arms=list(arms),
        verdict="undecided",
        why=why,
    )


# -- synthetic complexity -----------------------------------------------------
#
# The simplest comparison here, and the first where the two arms are genuinely
# two implementations rather than upstream twice: upstream's scscore service
# against the Rust port in wasm. Three refusals come before any claim — a
# corpus the arms do not share, fingerprint parameters they do not share, and
# a port whose arithmetic does not match the probes the weights were checked
# against — because each of them would otherwise turn into a page of score
# differences with one cause.


@dataclasses.dataclass(frozen=True)
class ComplexityComparison:
    arms: tuple[str, str]
    molecules: int
    judgements: list[Judgement]
    stats: dict[str, Any]
    scores: dict[str, Any] | None

    @property
    def verdict(self) -> Verdict:
        return overall(self.judgements)

    def as_json(self) -> dict[str, Any]:
        return {
            "arms": list(self.arms),
            "molecules": self.molecules,
            "verdict": self.verdict,
            "stats": self.stats,
            "scores": self.scores,
            "claims": [j.model_dump() if hasattr(j, "model_dump") else j for j in self.judgements],
        }


# Only `Parsed`: the scores are judged by delta, like template relevance's and
# the tree search's, because "how far off" is the useful answer and a lens
# comparing floats for equality would refute on the last bit. `complexity.Scored`
# exists for reading a recording, not for a claim.
COMPLEXITY_LENSES: tuple[type[Lens[Any, Any]], ...] = (complexity.Parsed,)

_COMPLEXITY_WHY = {
    "parsed": (
        "the same molecules were scored at all, so both RDKits accepted the same corpus",
        "one arm scored a molecule the other could not parse, which is not a difference in complexity",
    ),
}


def judge_complexity(
    a: complexity.Recording,
    b: complexity.Recording,
    *,
    tolerance: float = complexity.SCORE_TOLERANCE,
) -> ComplexityComparison:
    """Judge two scscore recordings against each other."""
    names = (a.arm, b.arm)
    molecules = complexity.covered(a, b)
    stats = {
        "molecules": {a.arm: len(a.cases), b.arm: len(b.cases)},
        "unscored": {a.arm: a.unscored, b.arm: b.unscored},
        "saturated": {a.arm: a.saturated, b.arm: b.saturated},
        "probes": {a.arm: a.probes.model_dump(), b.arm: b.probes.model_dump()},
        "fingerprint": {
            arm.arm: {
                "bits": arm.fp_len,
                "radius": arm.fp_radius,
                "chirality": arm.use_chirality,
            }
            for arm in (a, b)
        },
    }
    count = len(molecules) if molecules else 0

    def refuse(why: str) -> ComplexityComparison:
        claims = [_undecided(lens, names, why) for lens in COMPLEXITY_LENSES]
        claims.append(_undecided_complexity_scores(names, why))
        return ComplexityComparison(names, count, claims, stats, None)

    if molecules is None:
        return refuse("the arms scored different corpora, so there is nothing they both cover")
    wrong = [
        reason
        for arm in (a, b)
        for reason in complexity.disagrees_with_upstream_constants(arm)
    ]
    if wrong:
        # Checked against upstream's own constants rather than between the
        # arms, so two arms wrong in the same way cannot confirm each other.
        return refuse("an arm's fingerprint is not upstream's (" + "; ".join(wrong) + ")")
    differing = complexity.inputs_differ(a, b)
    if differing:
        return refuse("the arms were given different inputs (" + "; ".join(differing) + ")")
    for arm in (a, b):
        if arm.probes.compared and arm.probes.worst > tolerance:
            return refuse(
                f"{arm.arm}'s arithmetic is {arm.probes.worst:.3g} from the probes the weights "
                f"were checked against, which is past the {tolerance} this comparison allows: "
                "a score difference here would say nothing about the port's chemistry"
            )

    judgements = []
    for lens in COMPLEXITY_LENSES:
        deltas = _deltas(lens, a, b)
        confirmed, refuted = _COMPLEXITY_WHY[lens.name]
        judgements.append(
            _same(
                lens, names, deltas,
                confirmed=confirmed, refuted=refuted, observed=_observed(lens, a, b),
            )
        )
        if deltas:
            # Which molecules were scored at all decides what a score
            # difference would even be about, so the numbers are not compared
            # once that has moved.
            judgements.append(
                _undecided_complexity_scores(
                    names, "the arms scored different molecules: see `parsed`"
                )
            )
            return ComplexityComparison(names, count, judgements, stats, None)

    by_molecule = {case.smiles: case.score for case in b.cases}
    worst, where = 0.0, ""
    for case in a.cases:
        gap = abs(case.score - by_molecule[case.smiles])
        if gap > worst:
            worst, where = gap, case.smiles
    within = worst <= tolerance
    scores = {"compared": len(a.cases), "worst": worst, "where": where, "tolerance": tolerance}
    judgements.append(
        Judgement(
            prediction=f"scores: within {tolerance} in {names[0]} and {names[1]}",
            lens="complexity-scores",
            arms=list(names),
            verdict="confirmed" if within else "refuted",
            why=(
                f"{len(a.cases)} compared, worst {worst:.3g}"
                if within
                else f"{where} moved by {worst:.3g}"
            ),
            differences=0 if within else 1,
        )
    )
    return ComplexityComparison(names, count, judgements, stats, scores)


def _undecided_complexity_scores(arms: tuple[str, str], why: str) -> Judgement:
    return Judgement(
        prediction=f"scores: within tolerance in {arms[0]} and {arms[1]}",
        lens="complexity-scores",
        arms=list(arms),
        verdict="undecided",
        why=why,
    )


@dataclasses.dataclass(frozen=True)
class PlausibilityComparison:
    arms: tuple[str, str]
    reactions: int
    judgements: list[Judgement]
    stats: dict[str, Any]
    scores: dict[str, Any] | None

    @property
    def verdict(self) -> Verdict:
        return overall(self.judgements)

    def as_json(self) -> dict[str, Any]:
        return {
            "arms": list(self.arms),
            "reactions": self.reactions,
            "verdict": self.verdict,
            "stats": self.stats,
            "scores": self.scores,
            "claims": [j.model_dump() if hasattr(j, "model_dump") else j for j in self.judgements],
        }


# `Passes` first, because it is the claim that matters: `expand_one` compares
# the score with a threshold and keeps or discards the reaction, so a
# difference there is a search that explores a different tree, while a
# difference in the sixth decimal of a score that stays on the same side of
# the threshold changes nothing. `Readable` comes with it where both arms
# report fingerprints. The scores themselves are judged by delta afterwards.
PLAUSIBILITY_LENSES: tuple[type[Lens[Any, Any]], ...] = (plausibility.Passes,)

_PLAUSIBILITY_WHY = {
    "passes": (
        "every reaction was kept or discarded alike, so a search would explore the same tree",
        "a reaction one arm would keep and the other would discard",
    ),
    "readable": (
        "both arms read the same molecules, so no score stands for a parse failure",
        "one arm could read a molecule the other could not, and an unreadable one scores near 1.0",
    ),
}


def judge_plausibility(
    a: plausibility.Recording,
    b: plausibility.Recording,
    *,
    tolerance: float = plausibility.SCORE_TOLERANCE,
) -> PlausibilityComparison:
    """Judge two fast_filter recordings against each other."""
    names = (a.arm, b.arm)
    reactions = plausibility.covered(a, b)
    both_record_bits = a.records_bits and b.records_bits
    stats = {
        "reactions": {a.arm: len(a.cases), b.arm: len(b.cases)},
        "passing": {a.arm: a.passing, b.arm: b.passing},
        "borderline": {a.arm: a.borderline, b.arm: b.borderline},
        # How close the nearest reaction came to the threshold. A margin far
        # wider than the tolerance means `passes` agreed because nothing put
        # it in doubt, which a reader should see next to the claim.
        "margin": {a.arm: a.margin, b.arm: b.margin},
        "unreadable": {
            arm.arm: (arm.unreadable if arm.records_bits else None) for arm in (a, b)
        },
        "probes": {a.arm: a.probes.model_dump(), b.arm: b.probes.model_dump()},
        "threshold": a.threshold,
        "fingerprint": {
            arm.arm: {
                "bits": arm.fp_len,
                "radius": arm.fp_radius,
                "chirality": arm.use_chirality,
                "features": arm.use_features,
            }
            for arm in (a, b)
        },
    }
    count = len(reactions) if reactions else 0
    lenses_used: tuple[type[Lens[Any, Any]], ...] = PLAUSIBILITY_LENSES + (
        (plausibility.Readable,) if both_record_bits else ()
    )

    def refuse(why: str) -> PlausibilityComparison:
        claims = [_undecided(lens, names, why) for lens in lenses_used]
        claims.append(_undecided_plausibility_scores(names, why))
        return PlausibilityComparison(names, count, claims, stats, None)

    if reactions is None:
        return refuse("the arms scored different corpora, so there is nothing they both cover")
    wrong = [
        reason for arm in (a, b) for reason in plausibility.disagrees_with_upstream_constants(arm)
    ]
    if wrong:
        # Checked against upstream's own constants rather than between the
        # arms, so two arms wrong in the same way cannot confirm each other.
        # fast_filter's fingerprint is not scscore's — 2048 bits and no
        # chirality against 1024 and chirality — so this is the check that
        # catches a helper shared between the two.
        return refuse("an arm's fingerprint is not upstream's (" + "; ".join(wrong) + ")")
    differing = plausibility.inputs_differ(a, b)
    if differing:
        return refuse("the arms were given different inputs (" + "; ".join(differing) + ")")
    for arm in (a, b):
        if arm.probes.compared and arm.probes.worst > tolerance:
            return refuse(
                f"{arm.arm}'s arithmetic is {arm.probes.worst:.3g} from the probes the weights "
                f"were checked against, which is past the {tolerance} this comparison allows: "
                "a score difference here would say nothing about the port's chemistry"
            )
        if arm.probes.compared and not arm.probes.inside:
            # Every probe saturated, so the probe check passed without
            # comparing anything the sigmoid did not flatten first.
            return refuse(
                f"{arm.arm} checked {arm.probes.compared} probes and every one of them "
                "saturated, so its arithmetic was never actually tested"
            )

    judgements = []
    for lens in lenses_used:
        deltas = _deltas(lens, a, b)
        confirmed, refuted = _PLAUSIBILITY_WHY[lens.name]
        judgements.append(
            _same(
                lens, names, deltas,
                confirmed=confirmed, refuted=refuted, observed=_observed(lens, a, b),
            )
        )
    # No `readable` claim when only one arm reports its fingerprints, and not
    # even an undecided one: upstream's service returns a score and never a
    # fingerprint, so this is not a prediction that failed to be decided but a
    # question that cannot be put to it. An undecided claim here would also
    # make every run undecided, which would hide the claims that did hold. The
    # counts are in `stats["unreadable"]`, where a reader can see which arm
    # could be asked.

    by_reaction = {case.reaction: case.score for case in b.cases}
    worst, where = 0.0, ""
    for case in a.cases:
        gap = abs(case.score - by_reaction[case.reaction])
        if gap > worst:
            worst, where = gap, case.reaction
    within = worst <= tolerance
    scores = {"compared": len(a.cases), "worst": worst, "where": where, "tolerance": tolerance}
    judgements.append(
        Judgement(
            prediction=f"scores: within {tolerance} in {names[0]} and {names[1]}",
            lens="plausibility-scores",
            arms=list(names),
            verdict="confirmed" if within else "refuted",
            why=(
                f"{len(a.cases)} compared, worst {worst:.3g}"
                if within
                else f"{where} moved by {worst:.3g}, past the {tolerance} allowed"
            ),
            differences=0 if within else 1,
        )
    )
    return PlausibilityComparison(names, count, judgements, stats, scores)


def _undecided_plausibility_scores(arms: tuple[str, str], why: str) -> Judgement:
    return Judgement(
        prediction=f"scores: within tolerance in {arms[0]} and {arms[1]}",
        lens="plausibility-scores",
        arms=list(arms),
        verdict="undecided",
        why=why,
    )


# -- the pricer ---------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class PricerComparison:
    arms: tuple[str, str]
    molecules: int
    judgements: list[Judgement]
    stats: dict[str, Any]
    prices: dict[str, Any] | None

    @property
    def verdict(self) -> Verdict:
        return overall(self.judgements)

    def as_json(self) -> dict[str, Any]:
        return {
            "arms": list(self.arms),
            "molecules": self.molecules,
            "verdict": self.verdict,
            "stats": self.stats,
            "prices": self.prices,
            "claims": [j.model_dump() if hasattr(j, "model_dump") else j for j in self.judgements],
        }


# `Buyable` first, because it is what `is_terminal` reads: a difference there
# is a search that stops somewhere else, while a difference in a price only
# reaches a tree through `max_ppg` and the reported total. `Catalogue` last,
# and over the molecules whose lowest price is not tied.
PRICER_LENSES: tuple[type[Lens[Any, Any]], ...] = (pricer.Buyable, pricer.Catalogue)

_PRICER_WHY = {
    "buyable": (
        "every molecule is purchasable or not alike, so a search would stop in the same places",
        "a molecule one arm would stop at and the other would expand",
    ),
    "catalogue": (
        "each answer came from the same catalogue, where the lowest price was not tied",
        "the same molecule was answered from different catalogues",
    ),
}

#: A price difference worth reporting. Prices are decimal currency amounts
#: stored as doubles, so this is about representation rather than arithmetic:
#: there is no model here to be approximately right.
PRICE_TOLERANCE = 1e-9


def judge_pricer(
    a: pricer.Recording, b: pricer.Recording, *, tolerance: float = PRICE_TOLERANCE
) -> PricerComparison:
    """Judge two pricer recordings against each other.

    The refusals are what this component needs beyond the usual pair, and both
    of them are the same lesson from opposite ends. The pricer's answer space
    is `{hit, miss}`:

    - a corpus where **nothing** was found tests only the miss path, and two
      arms answering `0.0` to everything agree for free — which is also
      exactly what a pricer outage looks like, since upstream returns `0.0`
      for a refused connection;
    - a corpus where **everything** was found never exercises the miss path at
      all, and the miss is what makes a node non-terminal and the search go
      on.

    So a corpus has to straddle. This is the saturated-probe rule applied to a
    boolean: an agreement is only evidence over a set where disagreement was
    possible, and for a two-valued answer that means both values have to occur.
    """
    names = (a.arm, b.arm)
    molecules = pricer.covered(a, b)
    count = len(a.cases)
    stats = {
        "molecules": {a.arm: len(a.cases), b.arm: len(b.cases)},
        "found": {a.arm: a.found, b.arm: b.found},
        "missed": {a.arm: a.missed, b.arm: b.missed},
        # How many molecules the `catalogue` claim had to leave out, and so
        # how much of the corpus it actually covers.
        "ties": {a.arm: a.ties, b.arm: b.ties},
        "unreadable": {
            arm.arm: sum(1 for case in arm.cases if case.unreadable) for arm in (a, b)
        },
        "price_is_a_string": {
            arm.arm: sum(1 for case in arm.cases if case.price_is_a_string) for arm in (a, b)
        },
        "cheapest": {a.arm: a.cheapest, b.arm: b.cheapest},
        "catalogue": {a.arm: a.catalogue, b.arm: b.catalogue},
        "sources": {a.arm: a.sources, b.arm: b.sources},
    }

    def refuse(why: str) -> PricerComparison:
        claims = [_undecided(lens, names, why) for lens in PRICER_LENSES]
        claims.append(_undecided_prices(names, why))
        return PricerComparison(names, count, claims, stats, None)

    if molecules is None:
        return refuse("the arms priced different corpora, so there is nothing they both cover")
    differing = pricer.inputs_differ(a, b)
    if differing:
        return refuse("the arms were given different inputs (" + "; ".join(differing) + ")")
    for arm in (a, b):
        if arm.cases and arm.found == 0:
            return refuse(
                f"{arm.arm} found nothing purchasable in {len(arm.cases)} molecules, so only the "
                "miss path was tested — and a pricer that is down answers 0.0 to everything too"
            )
        if arm.cases and arm.missed == 0:
            return refuse(
                f"{arm.arm} found every one of {len(arm.cases)} molecules purchasable, so the "
                "miss path was never tested, and a miss is what keeps a node non-terminal"
            )

    judgements = []
    for lens in PRICER_LENSES:
        deltas = _deltas(lens, a, b)
        confirmed, refuted = _PRICER_WHY[lens.name]
        judgements.append(
            _same(
                lens, names, deltas,
                confirmed=confirmed, refuted=refuted, observed=_observed(lens, a, b),
            )
        )
        if lens is pricer.Buyable and deltas:
            # Every later claim is about molecules both arms agree are
            # purchasable. Reporting the consequences separately would say
            # two things happened when one did.
            judgements.append(
                _undecided(
                    pricer.Catalogue, names, "the arms disagree about buyability: see `buyable`"
                )
            )
            judgements.append(
                _undecided_prices(names, "the arms disagree about buyability: see `buyable`")
            )
            return PricerComparison(names, count, judgements, stats, None)

    worst, where = 0.0, None
    mine = {case.smiles: case for case in a.cases}
    for case in b.cases:
        other = mine.get(case.smiles)
        # Only where both found a price: a 0.0 against a 0.0 is two misses
        # agreeing, which `buyable` has already claimed, and comparing them
        # as numbers would pad this claim with cases it did not test.
        if other is None or not (case.buyable and other.buyable):
            continue
        gap = abs(case.ppg - other.ppg)
        if gap > worst:
            worst, where = gap, case.smiles
    compared = sum(1 for case in b.cases if case.buyable and mine.get(case.smiles, case).buyable)
    prices = {"compared": compared, "worst": worst, "where": where, "tolerance": tolerance}
    if compared:
        judgements.append(
            Judgement(
                prediction=f"prices: within {tolerance} in {names[0]} and {names[1]}",
                lens="prices",
                arms=list(names),
                verdict="confirmed" if worst <= tolerance else "refuted",
                why=(
                    f"{compared} prices compared, worst {worst:.3g}"
                    if worst <= tolerance
                    else f"{where} is priced {worst:.3g} apart"
                ),
                differences=0 if worst <= tolerance else 1,
            )
        )
    else:
        judgements.append(
            _undecided_prices(names, "no molecule was priced by both arms, so no price was compared")
        )
    return PricerComparison(names, count, judgements, stats, prices)


def _undecided_prices(arms: tuple[str, str], why: str) -> Judgement:
    return Judgement(
        prediction=f"prices: within tolerance in {arms[0]} and {arms[1]}",
        lens="prices",
        arms=list(arms),
        verdict="undecided",
        why=why,
    )


# -- one retrosynthetic expansion ---------------------------------------------
#
# The same order again, and here it is load-bearing in a new way: both arms are
# driven by one recording of what upstream's callees answered, so every number
# in play is an input. What is left to compare is the bookkeeping — which
# precursor sets survived, in what order, carrying which of those numbers.
# `askcos_verify.expansions` sets out why the seam is a recording.


@dataclasses.dataclass(frozen=True)
class ExpansionComparison:
    arms: tuple[str, str]
    molecules: int  # Molecules both arms answered usably, and so compared.
    judgements: list[Judgement]
    stats: dict[str, Any]
    scores: dict[str, Any] | None

    @property
    def verdict(self) -> Verdict:
        return overall(self.judgements)

    def as_json(self) -> dict[str, Any]:
        return {
            "arms": list(self.arms),
            "molecules_compared": self.molecules,
            "verdict": self.verdict,
            "stats": self.stats,
            "scores": self.scores,
            "claims": [j.model_dump() for j in self.judgements],
        }


# `Precursors` first: it is what a tree search reads, so a difference there is
# a search that explores somewhere else and every later difference is
# downstream of it. `Properties` and `Ranks` are exact — both arms replay one
# recording — and the scores come last, with a tolerance, because they are the
# only numbers either arm computes.
EXPANSION_LENSES: tuple[type[Lens[Any, Any]], ...] = (
    expansions.Precursors,
    expansions.Properties,
    expansions.Ranks,
)

_EXPANSION_WHY = {
    "precursors": (
        "every molecule kept the same precursor sets, in the same rank order, so a search "
        "would expand the same things in the same order",
        "a molecule whose surviving precursors, or their order, differ",
    ),
    "properties": (
        "every surviving outcome carries the same plausibility, scscore, rms_molwt, ring "
        "count and per-fragment prices",
        "an outcome carrying different recorded numbers in the two arms",
    ),
    "ranks": (
        "every outcome's contributors brought the same retro ranks, ties shared the same way",
        "an outcome whose contributors' retro ranks differ",
    ),
}


def judge_expansions(
    a: expansions.Recording,
    b: expansions.Recording,
    *,
    tolerance: float = expansions.SCORE_TOLERANCE,
) -> ExpansionComparison:
    """Judge two arms' expansions of one corpus against each other.

    Three refusals before any claim, and each is a way this comparison could
    confirm while testing nothing:

    - **different inputs.** The callee recording is one of them, by digest: two
      arms replaying different answers are not two implementations of one
      thing, and the difference would be read as a disagreement about
      chemistry.
    - **nothing both arms answered.** A molecule one arm refused, or whose
      recording came up short for the port, is nobody's disagreement
      (`expansions.covered`). If that leaves nothing, there is nothing to
      judge, and "the same precursors" over two empty corpora is true and
      worthless.
    - **every expansion a dead end.** An expansion with no outcomes is what a
      search reads as "nothing can make this", and a corpus of them is the
      saturated-probe fault in its expand_one shape: it would confirm just as
      loudly if the filter had been down, or the retro backend, or if dedup had
      dropped everything. The port says when the filter's answer was
      substituted (`filter_was_substituted`), which is the only way to tell an
      outage from chemistry here, and the stats carry it.
    """
    names = (a.arm, b.arm)
    molecules = expansions.covered(a, b)
    stats = {
        "molecules": {arm.arm: len(arm.expansions) for arm in (a, b)},
        "compared": len(molecules),
        "outcomes": {arm.arm: arm.outcomes for arm in (a, b)},
        "dead_ends": {arm.arm: arm.dead_ends for arm in (a, b)},
        # Reported for both arms, decidable by neither: a hole in the recording
        # and a refusal are the instrument's business, not a finding about
        # either implementation. Named rather than counted, because which
        # molecule it was is the whole of what makes it fixable.
        "refused": {arm.arm: arm.refused for arm in (a, b)},
        "incomplete": {arm.arm: arm.incomplete for arm in (a, b)},
        # The port's own counts of what it dropped and why. Upstream drops in
        # silence, so this is one-sided by construction and is never claimed.
        "dropped": {
            arm.arm: _dropped_totals(arm) for arm in (a, b) if any(e.dropped for e in arm.expansions)
        },
        "filter_outages": {
            arm.arm: sum(1 for e in arm.expansions if e.filter_was_substituted) for arm in (a, b)
        },
        "callees": {arm.arm: arm.callees for arm in (a, b)},
        "options": {arm.arm: arm.options.model_dump() for arm in (a, b)},
    }

    def refuse(why: str) -> ExpansionComparison:
        claims = [_undecided(lens, names, why) for lens in EXPANSION_LENSES]
        claims.append(_undecided_expansion_scores(names, why))
        return ExpansionComparison(names, len(molecules), claims, stats, None)

    differing = expansions.inputs_differ(a, b)
    if differing:
        return refuse("the arms were given different inputs (" + "; ".join(differing) + ")")
    if not molecules:
        return refuse(
            "no molecule was answered usably by both arms: "
            f"{a.arm} refused {len(a.refused)} and was short of {len(a.incomplete)}, "
            f"{b.arm} refused {len(b.refused)} and was short of {len(b.incomplete)}"
        )
    left, right = a.only(molecules), b.only(molecules)
    if not left.outcomes and not right.outcomes:
        return refuse(
            f"every one of the {len(molecules)} expansions both arms answered is a dead end, so "
            "there is no surviving precursor to agree about — which is also what a filter "
            "outage, a retro backend that answered nothing, and a dedup that dropped "
            "everything all look like"
        )

    judgements = []
    for lens in EXPANSION_LENSES:
        deltas = _deltas(lens, left, right)
        confirmed, refuted = _EXPANSION_WHY[lens.name]
        judgements.append(
            _same(
                lens, names, deltas,
                confirmed=confirmed,
                refuted=f"{refuted}: {_why_expansions(deltas)}",
                observed=_observed(lens, left, right),
            )
        )
        if lens is expansions.Precursors and deltas:
            # Everything after this is keyed on (molecule, outcome), so two
            # arms that kept different outcomes would have every later claim
            # report the same disagreement again under another name.
            for later in EXPANSION_LENSES[1:]:
                judgements.append(
                    _undecided(
                        later, names,
                        "the arms kept different precursors: see `precursors`",
                    )
                )
            judgements.append(
                _undecided_expansion_scores(
                    names, "the arms kept different precursors: see `precursors`"
                )
            )
            return ExpansionComparison(names, len(molecules), judgements, stats, None)

    drift = expansions.score_deltas(left, right, tolerance)
    scores = {**dataclasses.asdict(drift), "tolerance": tolerance}
    judgements.append(
        Judgement(
            prediction=f"scores: no computed score moved by more than {tolerance:g} relative, "
            f"between {names[0]} and {names[1]}",
            lens="scores",
            arms=list(names),
            verdict="confirmed" if drift.within else "refuted",
            why=(
                f"{drift.compared:,} scores compared, worst {drift.worst:.3g} "
                f"({drift.worst_relative:.3g} relative)"
                + (f" at {drift.where}" if drift.where else "")
            ),
            differences=0 if drift.within else 1,
        )
    )
    return ExpansionComparison(names, len(molecules), judgements, stats, scores)


def _dropped_totals(recording: expansions.Recording) -> dict[str, int]:
    totals: dict[str, int] = {}
    for expansion in recording.expansions:
        for reason, count in (expansion.dropped or {}).items():
            totals[reason] = totals.get(reason, 0) + int(count)
    return totals


def _why_expansions(deltas: Sequence[Delta[Any, Any]]) -> str:
    molecules = {getattr(d.key, "smiles", "?") for d in deltas}
    changed = sum(1 for d in deltas if isinstance(d, Changed))
    only = len(deltas) - changed
    return (
        f"{len(deltas)} differences across {len(molecules)} molecules; {changed} that both arms "
        f"have and disagree about, {only} that only one arm has"
    )


def _undecided_expansion_scores(arms: tuple[str, str], why: str) -> Judgement:
    return Judgement(
        prediction=f"scores: within tolerance in {arms[0]} and {arms[1]}",
        lens="scores",
        arms=list(arms),
        verdict="undecided",
        why=why,
    )
