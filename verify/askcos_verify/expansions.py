"""One retrosynthetic expansion, as each implementation answered it.

`expand_one` is orchestration: it canonicalises, deduplicates, checks ban
lists, filters, prices, scores, reranks and numbers. Every model it calls is
its own component with its own page, so the thing this comparison is about is
*the sequence and the bookkeeping* — and the bookkeeping is where a difference
stops being a tolerance and starts being a different tree.

**Both arms are driven by one recording of what upstream's own callees said.**
Upstream runs the expansion; what the retro backend, the filter, scscore, the
pricer and upstream's own RDKit answered along the way is written down; the
port replays exactly those answers. A difference is then the reshaping, with
nowhere else to hide. Letting the port call the models itself would leave every
difference free to be a model answering twice within its own tolerance — the
retro model's claim is "scores within 1e-4", not "identical", and 1e-4 in a
model score reorders two adjacent precursors and renumbers every rank below
them. `modules/expand_one/src/recorded.rs` is the other half of this seam and
says the same thing from the port's side.

What that buys, and what it costs, stated once:

- Every number in the recording is an **input**, so the claims here are about
  which outcomes survive, in what order, carrying which of those numbers. The
  models' own arithmetic is out of scope and is claimed on their own pages.
- A recording that is **short** is not a difference. The port reports what it
  asked for and did not find (`Answer::Incomplete`); such a molecule is
  reported and left out of every claim, because a hole in the input judged as
  a disagreement is an instrument fault dressed as a finding.

The claims, in the order a refutation is worth reading:

1. `precursors` — which precursor sets survived, in rank order. This is the one
   that matters: a tree search takes these, in this order, and asks about them
   next. Membership and order in one lens because a reordering *is* a different
   search, so splitting them would let a run report "the same precursors" about
   two different searches.
2. `properties` — the recorded numbers each surviving outcome ended up
   carrying: plausibility, scscore, rms_molwt, num_rings and the per-fragment
   prices. Replayed on both sides, so this is exact and any difference is an
   outcome that got somebody else's values attached.
3. `ranks` — the retro ranks every contributor brought with it. Upstream's rank
   ties *share* a number (`[0.5, 0.5, 0.2]` ranks `[1, 1, 3]`), so this claim
   is about the tie rule and about dedup's arrival order.
4. `scores` — `precursor_score` and `average_model_score`, judged last and with
   a tolerance, because they are the only floats either arm computes rather
   than replays: `np.power` against Rust's `powf`, and a sum in Python against
   a sum in Rust.

`dropped` (how many outcomes each of upstream's five rejections removed) is
**reported and never claimed**: upstream drops in silence and has no field for
it, so only the port can count. A claim nobody can decide, reported on every
run, is noise rather than rigour.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from ferment.lab.lens import Entry, Lens
from pydantic import BaseModel

#: How far `precursor_score` and `average_model_score` may move, **relatively**.
#:
#: Relative rather than absolute because the relevance heuristic is not a
#: probability: it is `-2*atoms^1.5 - ring_bonds^1.5 - 2*centres^2` divided by a
#: model score, so a precursor of forty heavy atoms whose model score is 0.01
#: scores about -5e4 while a purchasable one scores -0.001. One absolute
#: tolerance cannot be meaningful at both ends — 1e-9 refutes the first on
#: rounding, and anything loose enough for it says nothing about the second.
SCORE_TOLERANCE = 1e-9


class Price(BaseModel):
    """One fragment's price, as the arm that answered attached it.

    `source` is upstream's and is always `""` on the search path: the
    non-SMARTS branch of `_price_fragment` sets it so, and only the
    abstracted-group path (`HIGHER_LEVEL_MODEL_NAMES`) fills it in. Carried
    anyway, because a model name that turns that branch on is reachable from
    the UI and a silently dropped field is how a port comes to answer a
    different question.
    """

    fragment: str
    ppg: float
    source: str = ""


class Outcome(BaseModel):
    """One surviving precursor set, with everything it ended up carrying."""

    outcome: str
    #: Upstream's `average_model_score`, which is a **sum**: the divisor is the
    #: number of backends *asked*, so with one backend two templates reaching
    #: the same outcome score higher than either alone.
    average_model_score: float
    plausibility: float
    precursor_score: float
    precursor_rank: int
    scscore: float
    rms_molwt: float
    num_rings: int
    #: Per fragment, in the order the fragments appear in `outcome`.
    prices: list[Price] = []
    #: Every retro result that reached this outcome, in arrival order, by the
    #: rank it brought with it. Ties share a rank; see `Ranks`.
    ranks: list[int] = []


class Expansion(BaseModel):
    """What one molecule's expansion produced, or why it produced nothing."""

    smiles: str
    outcomes: list[Outcome] = []
    #: How many retro results arrived before dedup. Port-only; see the module
    #: docstring on `dropped`.
    proposed: int | None = None
    #: The port's count of what each rejection removed. Reported, not claimed.
    dropped: dict[str, int] | None = None
    #: Set when the implementation refused the request outright: a branch off
    #: the search path, an unreadable product, or a callee that answered a
    #: different number of things than it was asked about.
    refused: str | None = None
    #: What the port asked the recording for and did not find. **Not** a
    #: difference between implementations: a hole in the input, and every claim
    #: leaves this molecule out rather than judging it.
    incomplete: list[str] = []
    #: True when the filter answered nothing and upstream's 0.5 stood in for
    #: every reaction. Below the default threshold, so the node looks like a
    #: dead end and upstream has no way to say it was not one.
    filter_was_substituted: bool = False

    @property
    def usable(self) -> bool:
        """Can this molecule be compared at all?

        A refusal and a hole are both "this arm did not answer", and the second
        is the instrument's own fault rather than either implementation's. Both
        are excluded from the claims and counted in the report.
        """
        return self.refused is None and not self.incomplete


class Options(BaseModel):
    """What both arms were asked. Inputs, not results.

    Two arms given different backends, a different threshold or a different
    rerank are not two readings of one thing, and a comparison that judged them
    anyway would report the difference in the question as a difference in the
    answer.
    """

    retro_backend: str = "template_relevance"
    retro_model_name: str = "bkms_metabolic"
    max_num_templates: int = 100
    max_cum_prob: float = 0.995
    use_fast_filter: bool = True
    filter_threshold: float = 0.75
    rerank: str = "relevance_heuristic"
    banned_chemicals: list[str] = []
    banned_reactions: list[str] = []


class Recording(BaseModel):
    """One arm's expansions over one corpus of molecules."""

    arm: str
    options: Options
    #: Which recording both arms were driven by: the file's digest. The whole
    #: comparison rests on the two arms replaying *the same* callee answers, and
    #: this is the only fingerprint those megabytes have here.
    callees: str
    expansions: list[Expansion] = []

    def by_smiles(self) -> dict[str, Expansion]:
        return {expansion.smiles: expansion for expansion in self.expansions}

    def only(self, smiles: list[str]) -> Recording:
        """The same recording narrowed to these molecules, in this order."""
        held = self.by_smiles()
        return self.model_copy(
            update={"expansions": [held[s] for s in smiles if s in held]}
        )

    @property
    def refused(self) -> list[str]:
        return [e.smiles for e in self.expansions if e.refused is not None]

    @property
    def incomplete(self) -> list[str]:
        return [e.smiles for e in self.expansions if e.incomplete]

    @property
    def outcomes(self) -> int:
        return sum(len(e.outcomes) for e in self.expansions)

    @property
    def dead_ends(self) -> int:
        """Molecules that were expanded and kept nothing.

        Worth a number of its own: an expansion with no outcomes is what a
        search reads as "nothing can make this", and two arms agreeing on a
        page of them agree about an absence. `judge_expansions` refuses a run
        where *every* molecule is one.
        """
        return sum(1 for e in self.expansions if e.usable and not e.outcomes)

    def as_json(self) -> dict[str, Any]:
        return self.model_dump()


# -- reading each arm's answer ------------------------------------------------


def read_upstream(path: Path | str, *, arm: str = "upstream") -> Recording:
    """Read what `nix/golden/record_expand_one.py` wrote.

    The recorder keeps upstream's `get_outcomes` return value **verbatim**, and
    this is where it becomes the shape a lens reads. Deliberately not in the
    recorder: that script runs inside upstream's conda environment on an
    x86_64 fermenter, where nothing can be unit-tested, and a translation
    nobody can test is a second implementation of the thing being compared.
    `verify/tests/test_expansions.py` covers this function instead.
    """
    payload = json.loads(Path(path).read_text())
    options = Options(**payload["options"])
    expansions = []
    for case in payload["cases"]:
        if case.get("error"):
            expansions.append(Expansion(smiles=case["smiles"], refused=str(case["error"])))
            continue
        expansions.append(
            Expansion(
                smiles=case["smiles"],
                outcomes=[_upstream_outcome(result) for result in case["result"]],
            )
        )
    return Recording(
        arm=arm, options=options, callees=payload["callees"], expansions=expansions
    )


def _upstream_outcome(result: dict[str, Any]) -> Outcome:
    """One of upstream's final results, read through its own reshaping.

    The last block of `get_outcomes` moves every key it does not recognise into
    `precursor_properties` or `reaction_properties` by name, so the numbers are
    two levels down and the field that decides where they went is
    `PRECURSOR_PROPS`. Read by position rather than searched for: a key that
    moved would otherwise read as a zero.
    """
    properties = result.get("precursor_properties") or {}
    reaction = result.get("reaction_properties") or {}
    prices = properties.get("precursor_prices") or {}
    # In the order the fragments appear in the outcome, not the dict's: upstream
    # builds the dict by iterating `outcome.split(".")`, so the two agree in
    # CPython, and relying on that rather than on the string would make the
    # comparison depend on an insertion order the port has no reason to share.
    fragments = result["outcome"].split(".")
    return Outcome(
        outcome=result["outcome"],
        average_model_score=float(result["average_model_score"]),
        plausibility=float(reaction["plausibility"]),
        precursor_score=float(result["precursor_score"]),
        precursor_rank=int(result["precursor_rank"]),
        scscore=float(properties["scscore"]),
        rms_molwt=float(properties["rms_molwt"]),
        num_rings=int(properties["num_rings"]),
        prices=[
            Price(
                fragment=fragment,
                ppg=float((prices.get(fragment) or {}).get("ppg", 0.0)),
                source=str((prices.get(fragment) or {}).get("source", "") or ""),
            )
            for fragment in fragments
        ],
        ranks=[int(meta["rank"]) for meta in result.get("model_metadata") or []],
    )


def read_port(
    path: Path | str, *, arm: str, options: Options, callees: str
) -> Recording:
    """Read `expand-one-run`'s answers: one JSON object per line.

    `options` and `callees` are the arm's inputs and come from the caller
    rather than from the file, because the port's answer does not echo them —
    and an arm that cannot say what it was asked would make `inputs_differ`
    vacuous exactly when it matters.
    """
    expansions = []
    for line in Path(path).read_text().splitlines():
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        answer = json.loads(text)
        kind = answer.get("outcome")
        smiles = answer.get("smiles", "")
        if kind == "expanded":
            expansion = answer["expansion"]
            expansions.append(
                Expansion(
                    smiles=smiles,
                    outcomes=[_port_outcome(o) for o in expansion["outcomes"]],
                    proposed=int(expansion["proposed"]),
                    dropped=dict(expansion["dropped"]),
                    filter_was_substituted=bool(expansion["filter_was_substituted"]),
                )
            )
        elif kind == "refused":
            expansions.append(Expansion(smiles=smiles, refused=str(answer.get("why"))))
        elif kind == "incomplete":
            expansions.append(
                Expansion(smiles=smiles, incomplete=list(answer.get("missing") or []))
            )
        elif kind == "unreadable_request":
            # The runner's own wrapper around a line the module would not read
            # at all: a refusal by the harness, named as one rather than
            # silently absent, because a run that is short of a molecule looks
            # exactly like a corpus that never had it.
            expansions.append(
                Expansion(smiles=smiles, refused=f"unreadable request: {answer.get('why')}")
            )
        else:
            raise ValueError(f"{path}: an answer of an unknown kind: {kind!r}")
    return Recording(arm=arm, options=options, callees=callees, expansions=expansions)


def _port_outcome(outcome: dict[str, Any]) -> Outcome:
    return Outcome(
        outcome=outcome["outcome"],
        average_model_score=float(outcome["average_model_score"]),
        plausibility=float(outcome["plausibility"]),
        precursor_score=float(outcome["precursor_score"]),
        precursor_rank=int(outcome["precursor_rank"]),
        scscore=float(outcome["scscore"]),
        rms_molwt=float(outcome["rms_molwt"]),
        num_rings=int(outcome["num_rings"]),
        prices=[
            Price(
                fragment=price["fragment"],
                ppg=float(price["ppg"]),
                source=str(price.get("source") or ""),
            )
            for price in outcome.get("prices") or []
        ],
        ranks=[int(c["rank"]) for c in outcome.get("contributors") or []],
    )


# -- what the arms have to share before anything is judged --------------------


def covered(*recordings: Recording) -> list[str]:
    """The molecules every arm answered usably, in the first arm's order.

    Usably: a molecule one arm refused, or whose recording came up short for
    the port, is nobody's disagreement and is left out here rather than
    excused later. How many were left out is reported.
    """
    usable = [
        {e.smiles for e in recording.expansions if e.usable} for recording in recordings
    ]
    shared = set.intersection(*usable) if usable else set()
    return [e.smiles for e in recordings[0].expansions if e.smiles in shared]


def inputs_differ(a: Recording, b: Recording) -> list[str]:
    """Which inputs the two arms were not given alike, as readable phrases.

    The callee recording is one of them, by digest: two arms replaying
    different answers are not two implementations of one thing, and the
    difference would be reported as a disagreement about chemistry.
    """
    out = []
    for field in type(a.options).model_fields:
        mine, theirs = getattr(a.options, field), getattr(b.options, field)
        if mine != theirs:
            out.append(f"{field}: {mine!r} in {a.arm}, {theirs!r} in {b.arm}")
    if a.callees != b.callees:
        out.append(f"callees: {a.callees!r} in {a.arm}, {b.callees!r} in {b.arm}")
    return out


# -- the lenses ---------------------------------------------------------------


@dataclasses.dataclass(frozen=True, order=True)
class MoleculeKey:
    smiles: str


@dataclasses.dataclass(frozen=True, order=True)
class OutcomeKey:
    smiles: str
    outcome: str


@dataclasses.dataclass(frozen=True)
class Numbers:
    plausibility: float
    scscore: float
    rms_molwt: float
    num_rings: int
    prices: tuple[tuple[str, float, str], ...]


@dataclasses.dataclass(frozen=True)
class _OnRecording:
    recording: Recording


@dataclasses.dataclass(frozen=True)
class Precursors(_OnRecording, Lens[MoleculeKey, tuple[str, ...]]):
    """Which precursor sets survived, in rank order.

    **The claim that matters.** A tree search reads this list in this order and
    expands what is in it, so a dropped outcome is a route nobody will find and
    a reordering is a search that explores somewhere else first. Membership and
    order are one value on purpose: two arms that kept the same outcomes in a
    different order have not agreed about anything a search would do.
    """

    name = "precursors"

    def read(self) -> Iterator[Entry[MoleculeKey, tuple[str, ...]]]:
        for expansion in self.recording.expansions:
            if not expansion.usable:
                continue
            yield Entry(
                key=MoleculeKey(expansion.smiles),
                value=tuple(o.outcome for o in expansion.outcomes),
            )


@dataclasses.dataclass(frozen=True)
class Properties(_OnRecording, Lens[OutcomeKey, Numbers]):
    """The recorded numbers each surviving outcome ended up carrying.

    Both arms replay one recording, so this is exact and no tolerance applies:
    a difference is an outcome that got another outcome's plausibility, or a
    fragment priced in the wrong order, or a property read from the wrong
    spelling of the precursors. Upstream looks its properties up by
    `processed_precursors[outcome]` and its prices by fragment, and the port
    carries them positionally — two bookkeeping schemes that agree only if
    both are right.
    """

    name = "properties"

    def read(self) -> Iterator[Entry[OutcomeKey, Numbers]]:
        for expansion in self.recording.expansions:
            if not expansion.usable:
                continue
            for outcome in expansion.outcomes:
                yield Entry(
                    key=OutcomeKey(expansion.smiles, outcome.outcome),
                    value=Numbers(
                        plausibility=outcome.plausibility,
                        scscore=outcome.scscore,
                        rms_molwt=outcome.rms_molwt,
                        num_rings=outcome.num_rings,
                        prices=tuple(
                            (p.fragment, p.ppg, p.source) for p in outcome.prices
                        ),
                    ),
                )


@dataclasses.dataclass(frozen=True)
class Ranks(_OnRecording, Lens[OutcomeKey, tuple[int, ...]]):
    """The retro ranks each outcome's contributors brought with them.

    Upstream advances `current_rank` only when `normalized_model_score`
    changes, compared with `!=` on the float, so ties **share** a rank and the
    sequence has gaps: `[0.5, 0.5, 0.2]` ranks `[1, 1, 3]`. The tuple is in
    dedup's arrival order, which is also what breaks ties in the rerank — so a
    port that sorted unstably would match every score here and still disagree
    about every tied `precursor_rank`.
    """

    name = "ranks"

    def read(self) -> Iterator[Entry[OutcomeKey, tuple[int, ...]]]:
        for expansion in self.recording.expansions:
            if not expansion.usable:
                continue
            for outcome in expansion.outcomes:
                yield Entry(
                    key=OutcomeKey(expansion.smiles, outcome.outcome),
                    value=tuple(outcome.ranks),
                )


@dataclasses.dataclass(frozen=True)
class ScoreDrift:
    compared: int
    worst: float
    #: Relative, like the tolerance: `|a-b| / max(1, |a|, |b|)`.
    worst_relative: float
    where: str | None
    within: bool


def score_deltas(
    a: Recording, b: Recording, tolerance: float = SCORE_TOLERANCE
) -> ScoreDrift:
    """How far the two computed scores moved, outcome by outcome.

    Only the outcomes both arms kept: an outcome one arm dropped is the
    `precursors` claim's business, and counting it here as a missing score
    would report one difference twice.

    Both numbers at once because both are arithmetic neither arm replays —
    `average_model_score` is a sum of recorded scores, `precursor_score` is
    `np.power` against `powf` over them — and a reader wants to know whether
    anything moved, not which of two formulas it was. `where` names the worst.
    """
    theirs = {
        (e.smiles, o.outcome): o
        for e in b.expansions
        if e.usable
        for o in e.outcomes
    }
    compared, worst, worst_relative, where = 0, 0.0, 0.0, None
    for expansion in a.expansions:
        if not expansion.usable:
            continue
        for outcome in expansion.outcomes:
            other = theirs.get((expansion.smiles, outcome.outcome))
            if other is None:
                continue
            for field in ("average_model_score", "precursor_score"):
                mine, yours = getattr(outcome, field), getattr(other, field)
                compared += 1
                delta = abs(mine - yours)
                relative = delta / max(1.0, abs(mine), abs(yours))
                if relative > worst_relative:
                    worst, worst_relative = delta, relative
                    where = f"{expansion.smiles} {outcome.outcome} {field}"
    return ScoreDrift(
        compared=compared,
        worst=worst,
        worst_relative=worst_relative,
        where=where,
        within=worst_relative <= tolerance,
    )
