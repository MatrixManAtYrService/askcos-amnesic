"""The cumulative-probability cut, and why a lens has to know about it.

The service keeps templates in rank order until their probabilities sum to
`max_cum_prob` (0.999 in `modules/template_relevance/src/lib.rs` and in
upstream's handler), then stops. Two arms whose probabilities differ in the
seventh decimal therefore keep a *different number* of templates whenever the
sum crosses the threshold between two ranks — and the difference is always at
the end of the list. That is not the port disagreeing with upstream; it is
float arithmetic deciding a boundary case, and `nix/checks/compare_templ_rel.mjs`
has set those aside and counted them since phase 2.

This brings the same rule to the lenses, as FERMENT.md's design for them says:
*keep the items above the cut, and how many there were*. So the rule is applied
to each recording on its own, before any comparison:

    kept, set_aside = cut.apply(recording, logits)

Trailing answers whose rank sits within `BOUNDARY_TOLERANCE` of the threshold
are dropped from both arms and counted. Doing it per arm rather than pairwise
(the comparator trims the longer list down to the shorter one) keeps
`Same(Answers)` an equivalence relation instead of a tolerance: both arms are
narrowed to the answers that no amount of rounding could have removed, and
what is left is compared exactly.

**Where the numbers come from, and what that is worth.** The cut counts every
template above a rank, applied or not, so it cannot be recovered from a
recording: it needs the whole distribution. The logits come from the converted
ONNX graph (`nix run .#logits-templ-rel`), not from upstream's PyTorch
network, which exposes none. That is sound here for two reasons established
elsewhere, and worth stating rather than implying: the conversion derivation
checks the graph against PyTorch, and the two arms' fingerprints have been
measured identical for all 76 molecules of the corpus. It is an argument from
two other checks, not a measurement of upstream's own cut. A recording with no
logits to hand is therefore left alone rather than silently narrowed, and the
comparison says so.
"""

from __future__ import annotations

import dataclasses
import json
import math
from collections.abc import Mapping, Sequence
from pathlib import Path

from askcos_verify.lenses import Recording

# The handler's own default, which a call that omits the field gets.
MAX_CUM_PROB = 0.999
# A sum that reaches the threshold within this much is decided by the
# conversion's rounding rather than by the port. The measured case was 5.3e-8;
# `compare_templ_rel.mjs` uses the same figure for the same reason.
BOUNDARY_TOLERANCE = 1e-6


def read_logits(path: Path | str) -> dict[str, tuple[float, ...]]:
    """The logits of each molecule, by the SMILES the corpus gave.

    The file is what `nix run .#logits-templ-rel` writes: one case per
    molecule, with the canonical SMILES and bits it was computed from."""
    raw = json.loads(Path(path).read_text())
    return {
        case["smiles"]: tuple(float(x) for x in case["logits"]) for case in raw.get("cases") or []
    }


def cumulative(logits: Sequence[float]) -> tuple[float, ...]:
    """Cumulative probability by rank: `[rank]` is the sum of the top `rank`.

    Softmax in double precision, descending, with a prefix sum — the same
    computation as the comparator's `cumulativeProbability`, including the
    leading zero so that rank numbers index it directly (they are 1-based, and
    they count unapplied templates)."""
    if not logits:
        return (0.0,)
    top = max(logits)
    exps = [math.exp(x - top) for x in logits]
    total = sum(exps)
    probabilities = sorted((e / total for e in exps), reverse=True)
    prefix = [0.0]
    for p in probabilities:
        prefix.append(prefix[-1] + p)
    return tuple(prefix)


def at_boundary(
    prefix: Sequence[float],
    rank: int,
    *,
    max_cum_prob: float = MAX_CUM_PROB,
    tolerance: float = BOUNDARY_TOLERANCE,
) -> bool:
    """Is the cut at this rank decided by rounding?"""
    if len(prefix) < 2:
        return False
    return abs(prefix[min(rank, len(prefix) - 1)] - max_cum_prob) <= tolerance


@dataclasses.dataclass(frozen=True)
class Cut:
    """What applying the cut to one recording did."""

    recording: Recording
    set_aside: int  # Answers dropped because rounding decides them.
    undecided: tuple[str, ...]  # Molecules with no logits, left as they were.

    @property
    def applied(self) -> bool:
        return not self.undecided


def apply(
    recording: Recording,
    logits: Mapping[str, Sequence[float]],
    *,
    max_cum_prob: float = MAX_CUM_PROB,
    tolerance: float = BOUNDARY_TOLERANCE,
) -> Cut:
    """Narrow a recording to the answers the cut cannot have removed.

    A molecule whose logits are missing, or whose recording carries no rank
    numbers to look them up by, is left exactly as it was and named in
    `undecided`: narrowing a case by a rule that could not be evaluated for it
    would be worse than not narrowing it.
    """
    cases, set_aside, undecided = [], 0, []
    for case in recording.cases:
        mine = logits.get(case.smiles)
        if not mine or len(case.ranks) < len(case.answers):
            if case.answers:
                undecided.append(case.smiles)
            cases.append(case)
            continue
        prefix = cumulative(mine)
        keep = len(case.answers)
        while keep > 0 and at_boundary(prefix, case.ranks[keep - 1],
                                       max_cum_prob=max_cum_prob, tolerance=tolerance):  # fmt: skip
            keep -= 1
        set_aside += len(case.answers) - keep
        cases.append(
            dataclasses.replace(
                case,
                answers=case.answers[:keep],
                ranks=case.ranks[:keep],
                # Only upstream records scores, and they run parallel to the
                # answers, so the same tail goes.
                scores=case.scores[:keep] if case.scores else case.scores,
            )
        )
    return Cut(
        recording=dataclasses.replace(recording, cases=tuple(cases)),
        set_aside=set_aside,
        undecided=tuple(undecided),
    )
