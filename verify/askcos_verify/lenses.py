"""What "the same answer" means for template relevance, as lenses.

An arm of the experiment leaves behind a recording; a lens turns one into
entries, and `ferment.lab.lens.diff` compares two sets of entries without
caring which arm made them. The point of writing it this way is that the
decisions about what counts live here, once, instead of inside each
comparison:

- **The rank numbers are not part of the answer.** A template's rank counts
  every template above it, applied or not, so two unapplied templates whose
  logits differ in the seventh decimal can swap and move a returned
  template's number by one without changing a single precursor. That is a
  property of the backend's arithmetic, not of the chemistry, so `Answers`
  keys on position in rank order and `Ranks` carries the numbers separately,
  where a difference is visible without being fatal.
- **Scores are compared by their differences, not by a hash.** Upstream
  returns a score per template; the candidate's pipeline drops them, because
  the applied-template sets are what a route search consumes. The x86_64 and
  arm64 recordings of upstream agree on every template, rank and precursor,
  and their scores differ by at most 7.0035e-07 — so a bare `!=` on floats
  would refuse two runs that agree about everything that matters.

  Rounding to the tolerance and hashing that does not fix it: 37 of the 3377
  score pairs sit either side of a multiple of 1e-6, so quantising calls them
  different while they are a ten-millionth apart. A tolerance is not an
  equivalence relation, and `Same` wants one. `Scores` therefore yields exact
  values, and `score_deltas` compares them, so the claim is "no score moved
  by more than this" rather than "the scores hash alike".
- **The fingerprint is part of the input, not the answer.** If two arms
  disagree about the Morgan bits, nothing downstream is worth comparing, so
  `ModelInput` exists to fail first and say so.
- **Where a list of answers *ends* is not always part of the answer either.**
  The service stops at a cumulative probability, so the last template in is
  decided by arithmetic the two arms do slightly differently. That rule needs
  the whole distribution rather than a recording, so it lives next door in
  `cut`, and `compare` applies it to each arm before reading these lenses.

Two recording shapes feed these: upstream's (`golden/templ_rel_*.json`, from
`nix/golden/record_templ_rel.py`) and the candidate's (the digest written by
the page or by `digest-templ-rel`). `read_upstream` and `read_candidate`
normalise them; everything after that is shape-blind.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from ferment.lab.lens import Entry, Lens

# Scores agree to this much between architectures (the measured worst case was
# 7.004e-07). Beyond it, two runs are saying different things about a template.
SCORE_TOLERANCE = 1e-6


@dataclasses.dataclass(frozen=True, order=True)
class CaseKey:
    """One molecule of the corpus, by the SMILES the corpus gave."""

    smiles: str


@dataclasses.dataclass(frozen=True, order=True)
class AnswerKey:
    """One applied template of one molecule's answer, by its place in rank
    order — not by its rank number, which the backend's arithmetic can move."""

    smiles: str
    position: int


@dataclasses.dataclass(frozen=True)
class Fingerprint:
    """What the model was actually asked about."""

    canonical: str
    bits: tuple[int, ...]


@dataclasses.dataclass(frozen=True)
class Answer:
    """One applied template and what it produced. No score and no rank: those
    have their own lenses, with their own tolerances."""

    template_id: str
    precursors: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class RankNumbers:
    """The rank numbers a molecule's answer came back with, in order."""

    ranks: tuple[int, ...]


@dataclasses.dataclass(frozen=True)
class Score:
    """One template's score, exactly as the service gave it. Compared by
    `score_deltas`, never by equality."""

    template_id: str
    score: float


@dataclasses.dataclass(frozen=True)
class Case:
    """One molecule's recording, normalised across the two shapes."""

    smiles: str
    canonical: str
    bits: tuple[int, ...]
    answers: tuple[Answer, ...]
    ranks: tuple[int, ...]
    scores: tuple[Score, ...]  # Empty when the recording has none.
    error: str | None = None


@dataclasses.dataclass(frozen=True)
class Recording:
    """An arm's whole recording: its cases and what produced them."""

    arm: str
    versions: dict[str, str]
    cases: tuple[Case, ...]

    def by_smiles(self) -> dict[str, Case]:
        return {case.smiles: case for case in self.cases}

    def only(self, smiles: Iterable[str]) -> Recording:
        """This recording narrowed to `smiles`, in that order.

        A lens reads a whole recording, so narrowing has to happen before the
        reading rather than inside the comparison: two arms that answered
        different corpora would otherwise be judged on whatever they happened
        to share, with nothing in the result saying so (`covered`)."""
        have = self.by_smiles()
        return dataclasses.replace(self, cases=tuple(have[s] for s in smiles if s in have))


def read_upstream(path: Path | str, *, arm: str = "upstream") -> Recording:
    """Read a recording made against upstream's own service.

    `upstream_inputs` holds the fingerprint upstream computed (exact bits, from
    the module's own RDKit); `cases[].response` holds what the service
    answered. The response lists one entry per (template, precursor) pair, so
    the templates are grouped by rank the same way the candidate's pipeline
    groups them."""
    raw = json.loads(Path(path).read_text())
    inputs = (raw.get("upstream_inputs") or {}).get("cases") or {}
    versions = {
        k: str(v)
        for k, v in (raw.get("upstream_inputs") or {}).items()
        if k != "cases" and not isinstance(v, dict)
    }
    cases = []
    for case in raw.get("cases") or []:
        smiles = case["smiles"]
        given = inputs.get(smiles) or {}
        response = case.get("response") or {}
        answers, ranks, scores = _group(response)
        cases.append(
            Case(
                smiles=smiles,
                canonical=given.get("canonical", ""),
                bits=tuple(given.get("bits") or ()),
                answers=answers,
                ranks=ranks,
                scores=scores,
                error=case.get("error"),
            )
        )
    return Recording(arm=arm, versions=versions, cases=tuple(cases))


def _group(
    response: dict[str, Any],
) -> tuple[tuple[Answer, ...], tuple[int, ...], tuple[Score, ...]]:
    """Group a service response's (template, precursor) rows by rank, as
    `nix/browser/pipeline.mjs:shape` does, so both arms reduce the same way."""
    templates = response.get("templates") or []
    reactants = response.get("reactants") or []
    by_rank: dict[int, dict[str, Any]] = {}
    for i, template in enumerate(templates):
        rank = template["template_rank"]
        slot = by_rank.setdefault(
            rank,
            {"id": template["_id"], "score": template.get("template_score"), "precursors": []},
        )
        if i < len(reactants):
            slot["precursors"].append(reactants[i])
    ordered = [by_rank[rank] for rank in sorted(by_rank)]
    answers = tuple(
        Answer(template_id=slot["id"], precursors=tuple(sorted(set(slot["precursors"]))))
        for slot in ordered
    )
    scores = tuple(
        Score(template_id=slot["id"], score=float(slot["score"]))
        for slot in ordered
        if slot["score"] is not None
    )
    return answers, tuple(sorted(by_rank)), scores


def read_candidate(path: Path | str, *, arm: str) -> Recording:
    """Read a digest written by the page or by `digest-templ-rel`.

    The summary fields (`bits` as a count, `templates` as a count, `sha`) are
    enough to say whether two candidate runs agree, which is what
    `diff_digest.py` uses them for. A lens needs the entries themselves, so
    this reads the detail the digest carries beside them (`fp`, `answers`) and
    says plainly when a recording predates it, rather than quietly comparing
    nothing."""
    raw = json.loads(Path(path).read_text())
    versions = {k: str(v) for k, v in raw.items() if k.endswith("_version")}
    cases = []
    for case in raw.get("cases") or []:
        if "answers" not in case and not case.get("error"):
            raise ValueError(
                f"{path}: case {case['smiles']!r} carries only a summary "
                "(no `answers`); re-run the arm to record the comparable detail"
            )
        answers = tuple(
            Answer(template_id=a["id"], precursors=tuple(sorted(set(a.get("precursors") or ()))))
            for a in case.get("answers") or ()
        )
        ranks = case.get("ranks")
        cases.append(
            Case(
                smiles=case["smiles"],
                canonical=case.get("canonical", ""),
                bits=tuple(case.get("fp") or ()),
                answers=answers,
                ranks=tuple(int(r) for r in str(ranks).split(",") if r != "")
                if isinstance(ranks, str)
                else tuple(ranks or ()),
                scores=(),  # The candidate's pipeline does not keep scores.
                error=case.get("error"),
            )
        )
    return Recording(arm=arm, versions=versions, cases=tuple(cases))


@dataclasses.dataclass(frozen=True)
class _OnRecording:
    recording: Recording


@dataclasses.dataclass(frozen=True)
class ModelInput(_OnRecording, Lens[CaseKey, Fingerprint]):
    """What the model was asked: the canonical SMILES and the Morgan bits.

    First of the lenses on purpose. If two arms disagree here they are not
    answering the same question, and every difference further on is a
    consequence rather than a finding."""

    name = "model-input"

    def read(self) -> Iterator[Entry[CaseKey, Fingerprint]]:
        for case in self.recording.cases:
            yield Entry(
                key=CaseKey(case.smiles),
                value=Fingerprint(canonical=case.canonical, bits=case.bits),
            )


@dataclasses.dataclass(frozen=True)
class Answers(_OnRecording, Lens[AnswerKey, Answer]):
    """The applied templates in rank order, each with its precursor set. This
    is the answer a route search would consume, and the strictest thing both
    arms can be held to."""

    name = "answers"

    def read(self) -> Iterator[Entry[AnswerKey, Answer]]:
        for case in self.recording.cases:
            for position, answer in enumerate(case.answers):
                yield Entry(key=AnswerKey(case.smiles, position), value=answer)


@dataclasses.dataclass(frozen=True)
class Ranks(_OnRecording, Lens[CaseKey, RankNumbers]):
    """The rank numbers, kept apart from the answers so that two arms which
    agree about every template and precursor are not failed by an unapplied
    template swapping places above them."""

    name = "ranks"

    def read(self) -> Iterator[Entry[CaseKey, RankNumbers]]:
        for case in self.recording.cases:
            yield Entry(key=CaseKey(case.smiles), value=RankNumbers(case.ranks))


@dataclasses.dataclass(frozen=True)
class Scores(_OnRecording, Lens[AnswerKey, Score]):
    """Template scores, rounded to the tolerance. Only upstream records them,
    so this compares one upstream recording with another — two architectures,
    or two versions of upstream."""

    name = "scores"

    def read(self) -> Iterator[Entry[AnswerKey, Score]]:
        for case in self.recording.cases:
            for position, score in enumerate(case.scores):
                yield Entry(key=AnswerKey(case.smiles, position), value=score)


@dataclasses.dataclass(frozen=True)
class ScoreDrift:
    """How far two recordings' scores moved: the worst case, and the pairs
    that moved further than the tolerance allows."""

    compared: int
    worst: float
    worst_at: tuple[str, str] | None  # (smiles, template id)
    beyond: tuple[tuple[str, str, float], ...]  # (smiles, template id, delta)
    only_in_a: int = 0
    only_in_b: int = 0

    @property
    def within(self) -> bool:
        return not self.beyond and not self.only_in_a and not self.only_in_b


def score_deltas(a: Recording, b: Recording, tolerance: float = SCORE_TOLERANCE) -> ScoreDrift:
    """Compare two recordings' scores by how far apart they are.

    This is the shape a float comparison has to take: a worst case and a list
    of offenders, not a hash. A template present on one side only counts
    against the comparison rather than being skipped, so a recording that
    answered less cannot pass by saying less."""
    left = {(s.smiles, sc.template_id): sc.score for s in a.cases for sc in s.scores}
    right = {(s.smiles, sc.template_id): sc.score for s in b.cases for sc in s.scores}
    shared = left.keys() & right.keys()
    beyond, worst, worst_at = [], 0.0, None
    for key in sorted(shared):
        delta = abs(left[key] - right[key])
        if delta > worst:
            worst, worst_at = delta, key
        if delta > tolerance:
            beyond.append((key[0], key[1], delta))
    return ScoreDrift(
        compared=len(shared),
        worst=worst,
        worst_at=worst_at,
        beyond=tuple(beyond),
        only_in_a=len(left.keys() - right.keys()),
        only_in_b=len(right.keys() - left.keys()),
    )


def covered(*recordings: Recording) -> list[str]:
    """The molecules every recording has, in corpus order of the first. A
    prediction about arms that answered different corpora would otherwise be
    decided by which molecules they happened to share."""
    if not recordings:
        return []
    common: Iterable[str] = [case.smiles for case in recordings[0].cases]
    for other in recordings[1:]:
        have = other.by_smiles()
        common = [smiles for smiles in common if smiles in have]
    return list(common)
