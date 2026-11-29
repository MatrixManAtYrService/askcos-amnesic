"""What "the same synthetic complexity" means, as a lens.

SCScore is the simplest thing this repository compares: one molecule in, one
number out, no graph and no search. That makes it the right place to say
plainly what the comparison is for, because almost everything else about it is
infrastructure.

The decisions:

- **Scores are compared by difference, not equality**, and run 29 settled how
  much difference by measuring the same quantity three ways:

  | | worst, on 76 molecules or 204 fingerprints |
  |---|---|
  | upstream's `/scscore` against its own `/scscore_batch` | **4.29e-7** |
  | upstream against the port in wasm | 5.2e-7 |
  | the port against that machine's numpy, on fixed fingerprints | 5.77e-7 on x86_64, 6.32e-7 on aarch64 |

  **Upstream disagrees with itself by the same order as the port disagrees
  with upstream.** Its single route sums a vector through `np.dot(W.T, x)`
  and its batch route a stack through `np.matmul(x, W)` — two BLAS paths, and
  BLAS blocks and vectorises as it sees fit. So exact equality was never on
  offer from either side, and a comparison demanding it would have refuted
  upstream against upstream. The tolerance is a judgement about what a
  ranking could notice, stated rather than discovered.
- **The fingerprint parameters are inputs**, so two arms that disagree about
  them are not compared at all. Upstream's are constants in its source (1024
  bits, radius 2, chirality on); the port's come from the weights it loaded.
  A model re-converted at another width would otherwise produce a page of
  differences that all have one cause, reported as a finding about the score.
- **A score of 0.0 is not a small score.** Upstream returns it for a molecule
  whose fingerprint is empty — one RDKit could not parse — and the model's own
  range starts at 1.0. So the lens records it as what it is, and `unscored`
  counts them: two arms that agree on nothing but zeros agree about parsing,
  not about complexity.
- **Fingerprints are not compared, because upstream's are not observable.**
  Its service returns a score and nothing else. Attribution comes from the
  probes instead: the weights derivation ships fingerprints whose scores were
  computed by upstream's own arithmetic, and the port scores them before
  anything else runs. If the probes agree and the molecules do not, the
  difference is in the fingerprinting rather than in the network — which is
  the one thing a score-only API cannot tell you by itself.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from typing import Any

from ferment.lab.lens import Entry, Lens
from pydantic import BaseModel

# What a ranking could notice is nowhere near this; see the module docstring
# for why it is not zero.
SCORE_TOLERANCE = 1e-6

# Upstream's own constants, from `SCScorePrecursorPrioritizer.__init__` and
# `mol_to_fp`. Restated here so the port's weights can be checked against
# them rather than against themselves.
UPSTREAM_FP_LEN = 1024
UPSTREAM_FP_RADIUS = 2
UPSTREAM_USE_CHIRALITY = True
UPSTREAM_SCORE_SCALE = 5.0


class Component(BaseModel):
    """One component of a molecule, as the arm that recorded it saw it."""

    canonical: str = ""
    # Only the port records these: upstream's service does not return them.
    bits: list[int] = []
    score: float = 0.0


class Case(BaseModel):
    smiles: str
    score: float
    components: dict[str, Component] = {}


class Probes(BaseModel):
    """How far this arm's arithmetic is from the arithmetic the weights were
    checked against. Zero compared means the arm did not check."""

    compared: int = 0
    worst: float = 0.0


class Recording(BaseModel):
    """One arm's scores over one corpus."""

    arm: str
    fp_len: int
    fp_radius: int
    use_chirality: bool
    score_scale: float
    probes: Probes = Probes()
    cases: list[Case]

    @property
    def unscored(self) -> int:
        """Molecules scored 0.0: not complexity, but a fingerprint that was
        empty because nothing could be parsed."""
        return sum(1 for case in self.cases if case.score == 0.0)

    @property
    def saturated(self) -> int:
        """Molecules at exactly 1.0 or exactly the scale — the clamped
        sigmoid's ends, which are exact and so comparable without tolerance."""
        ends = (1.0, self.score_scale)
        return sum(1 for case in self.cases if case.score in ends)

    def as_json(self) -> dict[str, Any]:
        return self.model_dump()


def covered(*recordings: Recording) -> list[str] | None:
    """The molecules all the recordings cover, or None if they differ.

    As a set and in order: two arms that scored different corpora are not two
    readings of one thing, and a comparison over the intersection would be a
    quieter way of saying so.
    """
    first = [case.smiles for case in recordings[0].cases]
    for recording in recordings[1:]:
        if [case.smiles for case in recording.cases] != first:
            return None
    return first


def inputs_differ(a: Recording, b: Recording) -> list[str]:
    """Which of the inputs the two arms were not given alike.

    The fingerprint is as much an input as the molecule: at another width or
    without chirality the network sees something else entirely. Upstream's
    values are its own constants, so a port that converted its weights
    differently is caught here rather than reported as a disagreement about
    complexity.
    """
    out = []
    for field in ("fp_len", "fp_radius", "use_chirality", "score_scale"):
        mine, theirs = getattr(a, field), getattr(b, field)
        if mine != theirs:
            out.append(f"{field}: {mine!r} in {a.arm}, {theirs!r} in {b.arm}")
    return out


def disagrees_with_upstream_constants(recording: Recording) -> list[str]:
    """Where an arm's fingerprint parameters are not upstream's.

    Checked against the numbers in upstream's source rather than against the
    other arm, so that two arms which are wrong in the same way do not confirm
    each other — which is how a claim comes to agree for free.
    """
    wanted = {
        "fp_len": UPSTREAM_FP_LEN,
        "fp_radius": UPSTREAM_FP_RADIUS,
        "use_chirality": UPSTREAM_USE_CHIRALITY,
        "score_scale": UPSTREAM_SCORE_SCALE,
    }
    return [
        f"{field}: {getattr(recording, field)!r} in {recording.arm}, upstream's is {value!r}"
        for field, value in wanted.items()
        if getattr(recording, field) != value
    ]


@dataclasses.dataclass(frozen=True, order=True)
class MoleculeKey:
    smiles: str


@dataclasses.dataclass(frozen=True)
class _OnRecording:
    recording: Recording


@dataclasses.dataclass(frozen=True)
class Scored(_OnRecording, Lens[MoleculeKey, float]):
    """Each molecule's score, by its SMILES as the corpus spells it."""

    name = "scored"

    def read(self) -> Iterator[Entry[MoleculeKey, float]]:
        for case in self.recording.cases:
            yield Entry(key=MoleculeKey(case.smiles), value=case.score)


@dataclasses.dataclass(frozen=True)
class Parsed(_OnRecording, Lens[MoleculeKey, bool]):
    """Whether each molecule was scored at all.

    Separate from the score because a 0.0 is a parse failure rather than a low
    complexity, and because two arms can agree about every number while
    disagreeing about which molecules their RDKit accepted — which is the
    difference this repository was built to find, not a rounding error.
    """

    name = "parsed"

    def read(self) -> Iterator[Entry[MoleculeKey, bool]]:
        for case in self.recording.cases:
            yield Entry(key=MoleculeKey(case.smiles), value=case.score != 0.0)
