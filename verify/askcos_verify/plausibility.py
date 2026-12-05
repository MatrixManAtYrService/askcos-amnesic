"""What "the same plausibility" means, as a lens.

`fast_filter` takes a reaction and returns one number between 0 and 1. Like
scscore that makes it simple to compare, and unlike scscore the number is not
the thing the search uses: `expand_one` compares it with a threshold and
throws the reaction away or keeps it. So this module judges two things, and
the second one is the one that matters.

The decisions:

- **The verdict at the threshold is a claim of its own**, judged before the
  scores and separately from them. Two arms can agree on every score to six
  decimals and still disagree about a reaction whose score sits on the
  threshold; two arms can differ in the sixth decimal everywhere and never
  disagree about a single reaction. The first is a difference a search would
  notice and the second is not, so reporting only the worst score difference
  would describe the wrong thing. `passes` is therefore a lens, and
  `plausibility-scores` is the delta.
- **Scores are compared by difference, not equality.** Measured on this
  machine, the port is within **3.5e-6** of TensorFlow over 291 probe
  fingerprints — about five times scscore's gap, which is what a trunk of
  eleven 1024-wide matmuls and an `exp` in every activation should cost. The
  tolerance is 1e-5. BLAS and Eigen block and vectorise as they see fit and
  Eigen computes `exp` with its own polynomial rather than libm's, so exact
  equality was never on offer from either side.
- **A score of 1.0 is not a confident reaction.** Upstream fingerprints a
  SMILES RDKit cannot read as all zeros, and this network's output for the
  zero input saturates *upwards*: an unreadable reaction scores about 1.0 and
  sails through the filter. That is the opposite of scscore, where an
  unreadable molecule scores 0.0 and stands out below the model's range. So
  `unreadable` counts the cases where an arm recorded no bits at all, and two
  arms that agree on a page of 1.0s may be agreeing about failure.
- **The fingerprint parameters are inputs**, so two arms that disagree about
  them are not compared at all. Upstream's are explicit arguments in
  `fast_filter.py`'s `smiles_to_fp`: 2048 bits, radius 2, **no** chirality and
  **no** features. They are not scscore's, and a helper shared between the two
  would get one of them wrong and still look right — which is why they are
  checked against upstream's source per arm rather than against each other.
- **Fingerprints are recorded here, unlike scscore's.** Upstream's service
  returns only a score, so its fingerprints are still not observable; but the
  port's are, and a difference in them is the first place to look when the
  scores move. The probes say whether the arithmetic is even in question.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from typing import Any

from ferment.lab.lens import Entry, Lens
from pydantic import BaseModel

# Five times the 3.5e-6 the port and TensorFlow actually differ by over the
# probes, which is accumulation order rather than disagreement. Far below
# anything a threshold at 0.75 could notice — and `passes` is what catches the
# case where it could.
SCORE_TOLERANCE = 1e-5

# Upstream's own arguments, from `FastFilterScorer.smiles_to_fp`. Restated
# here so an arm is checked against upstream's source and not against the
# other arm.
UPSTREAM_FP_LEN = 2048
UPSTREAM_FP_RADIUS = 2
UPSTREAM_USE_CHIRALITY = False
UPSTREAM_USE_FEATURES = False

# The number that turns a score into a decision on the search path. It is
# `filter_threshold` in `mcts/options.py`, handed to `expand_one` under the
# name `fast_filter_threshold` (`mcts/api/expand_one_api.py`), and both
# default to 0.75.
UPSTREAM_THRESHOLD = 0.75


def keeps(score: float, threshold: float = UPSTREAM_THRESHOLD) -> bool:
    """Would upstream keep a precursor with this plausibility?

    Upstream's test is a rejection, not an acceptance:

        if plausibility < fast_filter_threshold:
            continue

    in `ExpandOneController.get_outcomes`. So a score landing **exactly** on
    the threshold is kept, and the rule is `>=` rather than `>`. The
    difference is one float, and it is reachable: the filter saturates to
    exactly 0.0 and 1.0 on inputs it cannot read (see the module docstring),
    so exact values are not hypothetical here even if 0.75 itself is unlikely.

    Written once and used by every arm, because three arms that each spell the
    comparison out are three chances to spell it differently — which is how
    this was wrong in the first place.
    """
    return score >= threshold


class Case(BaseModel):
    """One reaction, as the arm that recorded it saw it."""

    reaction: str
    score: float
    passes: bool
    # Only the port records these: upstream's service does not return them.
    # `None` means the arm's RDKit could not read that side at all, which is
    # not the same as a molecule with no bits set.
    product_bits: list[int] | None = None
    reactant_bits: list[int] | None = None


class Probes(BaseModel):
    """How far this arm's arithmetic is from the arithmetic the weights were
    checked against. Zero compared means the arm did not check.

    `inside` is how many of those probes TensorFlow did *not* saturate. A
    saturated probe agrees for free, so a probe set that drifted to the ends
    would report a small worst difference and mean nothing by it.
    """

    compared: int = 0
    worst: float = 0.0
    inside: int = 0


class Recording(BaseModel):
    """One arm's scores over one corpus of reactions."""

    arm: str
    fp_len: int
    fp_radius: int
    use_chirality: bool
    use_features: bool
    threshold: float
    probes: Probes = Probes()
    cases: list[Case]

    @property
    def passing(self) -> int:
        """Reactions this arm would keep."""
        return sum(1 for case in self.cases if case.passes)

    @property
    def records_bits(self) -> bool:
        """Does this arm report the fingerprints it used?

        The ported arm does; upstream's service returns a score and nothing
        else. So `readable` can only be compared when both sides do, and
        asking it of upstream would refute every reaction for the wrong
        reason.
        """
        return bool(self.cases) and all(
            case.product_bits is not None or case.reactant_bits is not None
            for case in self.cases
        )

    @property
    def unreadable(self) -> int:
        """Reactions where a side could not be read at all.

        Worth counting on its own because upstream scores these near 1.0 — the
        top of the range — so they pass the filter rather than standing out.
        """
        return sum(
            1
            for case in self.cases
            if case.product_bits is None or case.reactant_bits is None
        )

    @property
    def borderline(self) -> int:
        """Reactions whose score is within the tolerance of the threshold.

        These are the only ones where a score difference inside the tolerance
        could still flip a decision, so a run with none of them is one where
        `passes` agreeing was never in doubt.
        """
        return sum(
            1 for case in self.cases if abs(case.score - self.threshold) <= SCORE_TOLERANCE
        )

    @property
    def margin(self) -> float:
        """How close the nearest reaction came to the threshold.

        `borderline` counts the reactions where a difference inside the score
        tolerance could flip a decision; this says how much room there was.
        A margin far larger than the tolerance means `passes` agreed because
        nothing in the corpus put it in doubt — which is worth reporting
        rather than reading as a strong result. Measured in run 33 over 287
        reactions: **5.3e-4**, which is 53 times the score tolerance and 136
        times the port's worst actual difference. So the decision claim has
        real headroom but is not unreachable: a port five hundred times worse
        than this one would start flipping decisions.
        """
        if not self.cases:
            return 0.0
        return min(abs(case.score - self.threshold) for case in self.cases)

    def as_json(self) -> dict[str, Any]:
        return self.model_dump()


def covered(*recordings: Recording) -> list[str] | None:
    """The reactions all the recordings cover, or None if they differ.

    As a set and in order: two arms that scored different corpora are not two
    readings of one thing, and a comparison over the intersection would be a
    quieter way of saying so.
    """
    first = [case.reaction for case in recordings[0].cases]
    for recording in recordings[1:]:
        if [case.reaction for case in recording.cases] != first:
            return None
    return first


def inputs_differ(a: Recording, b: Recording) -> list[str]:
    """Which of the inputs the two arms were not given alike.

    The fingerprint parameters and the threshold are all inputs: at another
    width the network sees something else entirely, and at another threshold
    `passes` is a different question. A port converted differently is caught
    here rather than reported as a disagreement about chemistry.
    """
    out = []
    for field in ("fp_len", "fp_radius", "use_chirality", "use_features", "threshold"):
        mine, theirs = getattr(a, field), getattr(b, field)
        if mine != theirs:
            out.append(f"{field}: {mine!r} in {a.arm}, {theirs!r} in {b.arm}")
    return out


def disagrees_with_upstream_constants(recording: Recording) -> list[str]:
    """Where an arm's fingerprint parameters are not upstream's.

    Checked against the numbers in upstream's source rather than against the
    other arm, so that two arms which are wrong in the same way do not confirm
    each other — which is how a claim comes to agree for free. The threshold is
    not checked here: it is a caller's choice in upstream too, so the arms only
    have to agree with each other about it.
    """
    wanted = {
        "fp_len": UPSTREAM_FP_LEN,
        "fp_radius": UPSTREAM_FP_RADIUS,
        "use_chirality": UPSTREAM_USE_CHIRALITY,
        "use_features": UPSTREAM_USE_FEATURES,
    }
    return [
        f"{field}: {getattr(recording, field)!r} in {recording.arm}, upstream's is {value!r}"
        for field, value in wanted.items()
        if getattr(recording, field) != value
    ]


@dataclasses.dataclass(frozen=True, order=True)
class ReactionKey:
    reaction: str


@dataclasses.dataclass(frozen=True)
class _OnRecording:
    recording: Recording


@dataclasses.dataclass(frozen=True)
class Scored(_OnRecording, Lens[ReactionKey, float]):
    """Each reaction's score, by the reaction SMILES as the corpus spells it."""

    name = "plausibility"

    def read(self) -> Iterator[Entry[ReactionKey, float]]:
        for case in self.recording.cases:
            yield Entry(key=ReactionKey(case.reaction), value=case.score)


@dataclasses.dataclass(frozen=True)
class Passes(_OnRecording, Lens[ReactionKey, bool]):
    """Whether each reaction survives the filter.

    The claim that matters: this is what `expand_one` does with the score, so
    a difference here is a search that would explore a different tree, and an
    agreement here holds even when every score differs in the sixth decimal.
    """

    name = "passes"

    def read(self) -> Iterator[Entry[ReactionKey, bool]]:
        for case in self.recording.cases:
            yield Entry(key=ReactionKey(case.reaction), value=case.passes)


@dataclasses.dataclass(frozen=True)
class Readable(_OnRecording, Lens[ReactionKey, bool]):
    """Whether both sides of each reaction could be read at all.

    Separate from the score because an unreadable reaction scores near 1.0
    here, so two arms could agree on a confident number while disagreeing
    about whether either of them understood the molecule.
    """

    name = "readable"

    def read(self) -> Iterator[Entry[ReactionKey, bool]]:
        for case in self.recording.cases:
            readable = case.product_bits is not None and case.reactant_bits is not None
            yield Entry(key=ReactionKey(case.reaction), value=readable)
