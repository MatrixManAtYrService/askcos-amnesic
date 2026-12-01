"""Upstream's pricer against the rules written down for the port.

The pricer is the search's **terminating condition**: under the default
`termination_logic` of `{"and": ["buyable"]}` a chemical node is terminal if
and only if `bool(ppg)`. So a disagreement here does not move a score, it
changes the *shape* of the tree — the hardest kind of divergence to read
backwards, because the two searches then ask different questions and every
later difference is downstream of this one.

**The comparison was built before the implementation, on purpose**, and the
implementation has since landed beside it. Five arms now, and the point of
having five is that each pair differs in exactly one thing:

- **`upstream-service`** asks the gateway's `/api/pricer/lookup-smiles` the
  way MCTS does — `canonicalize=False`, `source` from `buyables_source` — and
  reads the answer through `PricerAPI`'s own semantics, including the part
  where a refused connection and a catalogue miss are both `0.0`.
- **`rules`** asks Mongo directly for every row matching the same string, in
  cursor order, and hands them to `pricer.priced`, the rules read off
  upstream's source. Against the service this asks: *are the sentences I
  wrote after reading the Python true of the running system?* Cursor order
  matters and is kept: `min` over an unsorted `find` resolves a tie by
  whichever row came first, so an arm that sorted would disagree with
  upstream on the common solvents, where several catalogues list the same
  price.
- **`parquet`** asks the file the tab will read — `askcos_verify.buyables`,
  built from the same four `json.gz` the seed loaded, collapsed by the same
  upsert-on-`_id` rule — and hands *those* rows to the same `pricer.priced`.
  Against `rules` it differs in one thing only, where the rows came from, so
  a disagreement is attributable to the conversion or to the query and not to
  a second transcription of `lookup_smiles`.
- **`port`** is the implementation: DuckDB-WASM over that same file, with
  `modules/pricer` — the Rust crate the tab will carry — deciding what the
  rows mean. Against `parquet` it differs in one thing only, which *rules*
  ran, so the two together say whether a difference is in the file or in the
  code that reads it. Everything before this arm was a claim about a
  description; this is the first claim about the thing.
- **`tab`** is that same implementation in a headless browser: DuckDB-WASM's
  async API with the engine in a worker, the parquet extension installed from
  the page's own origin because a browser has no HOME to search, and the
  catalogue arriving over HTTP. Against `port` it differs in those three
  things and in nothing else — same SQL file, same crate — so the pair says
  whether a difference is in the code or in the place it runs. This is the arm
  that makes the pricer's claim about the thing that ships.

Beside the arms is a claim the corpus cannot make: `catalogue_matches`
compares **every** row of the file against every row of the collection, by
`_id`. A corpus drawn from the catalogue cannot contain a row the conversion
never wrote, so the cheap version of this comparison is precisely the one
that cannot see a dropped row — and a dropped row is a molecule the port
calls unpurchasable, which is a node the search walks past.

**What the corpus has to do, and why it is built rather than written.** The
pricer's answer space is `{hit, miss}`, so a corpus that lands entirely on one
side is a vacuous probe: all misses is indistinguishable from a pricer outage
agreeing with a pricer outage, and all hits never tests the miss that keeps a
node non-terminal. `judge_pricer` refuses both. The corpus is therefore drawn
from the catalogue itself — deterministically, by sorted position, so the same
seed digest gives the same molecules — and padded with near-misses made by
mangling those same strings. A near-miss is the interesting miss: it is what a
canonicaliser disagreement looks like from the pricer's side.

**The claim this experiment cannot make, and which matters more than the one
it can.** MCTS calls the pricer with `canonicalize=False`, so the lookup is an
exact string match and the canonical spelling comes from the caller. The real
risk in this component is therefore the *canonicaliser* upstream of it: a
molecule our RDKit renders differently is a catalogue miss, a miss is a
non-terminal node, and the search goes somewhere else. That claim lives in
`docs/equivalence/chemistry.md`, where it is ✅ over a 76-molecule corpus — and
the catalogue is a corpus it has never been measured over. `spellings` below
is the first step: it counts how many sampled catalogue rows are stored in a
form upstream's own RDKit would not produce, because those rows are
unreachable for *upstream* too, and that is a fragility to mirror rather than
fix.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from ferment.flow import FlowExperiment, experiment, note, stage
from pydantic import BaseModel

from askcos_verify import buyables, compare, datasets, pricer, stack, stages
from askcos_verify.stages import (
    REPO,
    Broken,
    Seeded,
    arch,
    catalogue_path,
    data_root,
    present,
    run_fetching,
    seed_key,
    seeded,
    upstream_up,
    wait_until_up,
    work_path,
)

MONGO = "mongodb://127.0.0.1:27017"


class Drawn(BaseModel):
    """The corpus a run was built from. A model rather than a dict, because a
    stage's value crosses a process boundary as JSON and comes back typed only
    if something says what the type is.

    **It carries the molecules, not only the path to them.** Run 42 reused run
    40's `tied` checkpoint over run 40's corpus: the stage's arguments were the
    seed digest and a filename, the sampling rule had changed underneath both,
    and nothing in the fingerprint could tell. Every stage that consumes a
    corpus now takes the molecules themselves, so the content is in its
    fingerprint by construction rather than by a name that is kept in step by
    hand. `digest` is for naming the file and for reading the logs.
    """

    path: str
    #: sha256 of the molecules, in order: the corpus's identity.
    digest: str
    count: int
    hits: int
    #: Every molecule, hits then deliberate misses.
    molecules: list[str]
    #: The sampled catalogue rows, apart from the mangles: what `spellings`
    #: may be asked about, since the mangles are absent on purpose.
    sampled: list[str]


class Ambiguous(BaseModel):
    """The corpus molecules the catalogue prices ambiguously."""

    molecules: list[str]


class Reachable(BaseModel):
    """How much of the sampled catalogue a canonical-SMILES lookup can reach."""

    canonical: int
    unreachable: int
    examples: list[dict[str, str]]


class Converted(BaseModel):
    """The catalogue as the port reads it, and what the conversion found.

    Two files. `path` is the verification artifact, which carries upstream's
    `_id` so a difference against Mongo is attributable to a row; `slim` is
    what the page downloads, holding only the three columns the pricer
    answers with. `_id` is two thirds of the full file.
    """

    path: str
    rows: int
    bytes: int
    census: dict[str, object]
    slim: str
    slim_bytes: int
    #: The slim file against the full one, row for row in stored order.
    projection: dict[str, object]


class Matched(BaseModel):
    """The file against the collection, row for row."""

    difference: dict[str, object]
    agrees: bool


@dataclasses.dataclass
class Params:
    """What the run was submitted with (`--param name=value`)."""

    # The gateway is needed because that is the door MCTS knocks on; mongo
    # because that is where the answer is. `mcts` is not: nothing here runs a
    # search.
    modules: str = "mongo,gateway"
    # The priced profile, necessarily: this experiment is about the catalogue.
    profile: str = "bkms"
    # How many catalogue rows to sample, and how many near-misses to make from
    # them. Both sides of the answer space, by construction rather than by
    # luck — see the module docstring.
    hits: int = 200
    misses: int = 50
    # `buyables_source` as MCTS would pass it. None means every source, which
    # is upstream's default. An empty list is a different thing again and
    # short-circuits the lookup before Mongo is touched; it is not reachable
    # from here on purpose.
    sources: str = ""
    tolerance: float = compare.PRICE_TOLERANCE


def _loads_into(name: str) -> str:
    """Which `database.collection` a seed file loads into, qualified the way
    `pricer.COLLECTION` is."""
    dataset = datasets.BY_NAME[name]
    return f"{dataset.database}.{dataset.collection}"


def _catalogue_files(found: list[tuple[str, str]]) -> tuple[tuple[str, str], ...]:
    """The profile's buyables files, in load order, with their digests.

    **In load order**, which is `wanted`'s order and `deploy.sh`'s: the four
    upsert into one another, so a different order is a different catalogue
    wherever an `_id` repeats (4,461 documents of 744,180 do).
    """
    return tuple((name, digest) for name, digest in found if _loads_into(name) == pricer.COLLECTION)


def _sources(p: Params) -> list[str] | None:
    named = [s.strip() for s in p.sources.split(",") if s.strip()]
    return named or None


# -- stages -------------------------------------------------------------------


@stage("pricer-comparison-works-{commit}", uses_stack=False, reads=True)
def comparison_works(commit: str) -> dict[str, str]:
    """Ask the comparison whether it can tell anything, before anything runs.

    An implementation against itself must confirm; a flipped decision must
    refute; a moved price must refute while leaving the decision alone; and
    both vacuous corpora — nothing found, everything found — must be refused.
    The last two are the fault this repository keeps finding in its own
    instruments, so they are checked rather than trusted.
    """
    cases = [
        pricer.Case(smiles="CCO", ppg=1.5, buyable=True, source="mcule", rows=2),
        pricer.Case(smiles="c1ccccc1", ppg=0.0, buyable=False, rows=0),
        pricer.Case(smiles="CC(=O)O", ppg=15.0, buyable=True, source="sigma", rows=1),
        pricer.Case(smiles="[Pu]", ppg=0.0, buyable=False, rows=0),
    ]
    base = pricer.Recording(arm="fixture", catalogue="fixture", sources=None, cases=cases)

    same = compare.judge_pricer(base, base.model_copy(update={"arm": "fixture-again"}))
    if same.verdict != "confirmed":
        raise Broken(f"an implementation is not equivalent to itself: {same.verdict}")

    flipped = list(cases)
    flipped[1] = pricer.Case(smiles="c1ccccc1", ppg=4.0, buyable=True, source="sigma", rows=1)
    decision = compare.judge_pricer(
        base, base.model_copy(update={"arm": "flipped", "cases": flipped})
    )
    if decision.verdict != "refuted":
        raise Broken(f"a molecule one arm would stop at was not refuted: {decision.verdict}")

    dearer = list(cases)
    dearer[0] = pricer.Case(smiles="CCO", ppg=1.6, buyable=True, source="mcule", rows=2)
    priced = compare.judge_pricer(base, base.model_copy(update={"arm": "dearer", "cases": dearer}))
    if priced.verdict != "refuted":
        raise Broken(f"a moved price was not refuted: {priced.verdict}")
    if next(j for j in priced.judgements if j.lens == "buyable").verdict != "confirmed":
        raise Broken("a moved price was reported as a disagreement about buyability")

    empty = [pricer.Case(smiles=c.smiles, ppg=0.0, buyable=False, rows=0) for c in cases]
    nothing = pricer.Recording(arm="nothing", catalogue="fixture", sources=None, cases=empty)
    if compare.judge_pricer(nothing, nothing.model_copy(update={"arm": "also"})).verdict != (
        "undecided"
    ):
        raise Broken("a corpus where nothing was found was believed")

    full = [
        pricer.Case(smiles=c.smiles, ppg=2.0, buyable=True, source="mcule", rows=1) for c in cases
    ]
    everything = pricer.Recording(arm="all", catalogue="fixture", sources=None, cases=full)
    if compare.judge_pricer(everything, everything.model_copy(update={"arm": "also"})).verdict != (
        "undecided"
    ):
        raise Broken("a corpus where everything was found was believed")

    # And the catalogue comparison, which is a different instrument with the
    # same failure available to it: it is a set difference, and a set
    # difference over an empty side finds nothing wrong with anything.
    shelf = [
        {"_id": "a", "smiles": "CCO", "ppg": 1.5, "source": "MC", "lead_time": "", "properties": []},
        {"_id": "b", "smiles": "CCO", "ppg": 9.0, "source": "CS", "lead_time": "", "properties": []},
        {"_id": "c", "smiles": "c1ccccc1", "ppg": 46.0, "source": "EM", "lead_time": "", "properties": []},
    ]
    whole = buyables.digests(iter(shelf))
    if not buyables.differences(whole, dict(whole)).agrees:
        raise _blunt("a catalogue is not identical to itself")
    dropped = buyables.differences(whole, {k: v for k, v in whole.items() if k != "b"})
    if dropped.agrees or dropped.only_in_collection != 1:
        raise _blunt("a row missing from the file was not reported")
    dearer = buyables.digests(iter([{**shelf[0], "ppg": 1.6}, *shelf[1:]]))
    moved = buyables.differences(whole, dearer)
    if moved.agrees or moved.answers_differ != 1:
        raise _blunt("a row whose price moved was not reported")
    aside = buyables.digests(iter([{**shelf[0], "lead_time": "3weeks"}, *shelf[1:]]))
    carried = buyables.differences(whole, aside)
    if not carried.agrees or carried.carried_differs != 1:
        raise _blunt(
            "a field the search never reads was counted as a disagreement about a price"
        )
    try:
        buyables.differences({}, dict(whole))
    except buyables.BuildError:
        pass
    else:
        raise _blunt("a comparison against an empty collection was believed")

    note(self_equivalent=same.verdict, flipped=decision.verdict, moved_price=priced.verdict)
    return {
        "confirmed": same.verdict,
        "flipped_decision": decision.verdict,
        "moved_price": priced.verdict,
        "nothing_found": "refused",
        "everything_found": "refused",
        "catalogue_identical": "confirmed",
        "dropped_row": "refuted",
        "moved_row": "refuted",
        "carried_field": "set aside",
        "empty_collection": "refused",
    }


def _written(path: str, what: str) -> Path:
    """The file, or a refusal that names why it might be missing.

    Run 45's failure, in the form a later run would otherwise meet again: a
    conversion keyed on the seed digest is reused across a checkpoint restore,
    which rolls the volume back past the point where its files were written,
    and the consumer gets a `FileNotFoundError` from pyarrow with no hint that
    a rollback is what happened. The files now live off the volume (see
    `stages.catalogue_path`), so this guard should never fire -- and if it
    does, it should say the thing that took an hour to work out.
    """
    out = Path(path)
    if not out.exists():
        raise Broken(
            f"{what} is missing: {path}. The stage that writes it was reused rather than re-run, "
            "so either it wrote somewhere a checkpoint restore has since rolled back (the "
            "workload's volume -- see stages.catalogue_path) or the file was removed by hand."
        )
    return out


def _blunt(said: str) -> Broken:
    """A failure of the catalogue comparison rather than of the pricer's."""
    return Broken(f"the catalogue comparison cannot tell things apart: {said}")


@stage("pricer-corpus-{key}", checkpoint=True, uses_stack=False, reads=True)
def corpus(start: Seeded, key: str, hits: int, misses: int) -> Drawn:
    """Draw a corpus from the catalogue, straddling hit and miss by construction.

    Deterministic in the catalogue and in the counts, and in nothing else: the
    rows are taken by position from a `smiles`-sorted scan, so the same seed
    digest gives the same molecules however often this runs and on whichever
    arm. Sampling with a random seed would be reproducible too, but only for
    whoever remembered the seed — the digest is already in the stage's name.

    The misses are made by **mangling the sampled strings**, not invented: an
    invented SMILES misses for uninteresting reasons, while a sampled one with
    a bond or a branch moved is what a canonicaliser disagreement looks like
    from the pricer's side. Each is checked against the catalogue and kept
    only if it really is absent, because a mangle that happens to land on
    another real row would quietly turn a miss into a hit and the corpus would
    stop straddling.
    """
    from pymongo import MongoClient

    wait_until_up(start.modules)
    client: MongoClient = MongoClient(MONGO, serverSelectionTimeoutMS=30_000)
    rows = client["askcos"]["buyables"]

    # `count_documents`, not `estimated_document_count`: the estimate reads
    # collection metadata and can lag. Run 40 drew its sample against 719,250
    # when the catalogue holds 739,719, which moved the sampling step by 3%
    # and is harmless — but a number this stage reports as the size of the
    # catalogue should be the size of the catalogue.
    total = rows.count_documents({})
    if total < hits:
        raise Broken(f"the catalogue holds {total} rows, fewer than the {hits} asked for")
    # Every `step`th molecule of a sorted scan: spread across the catalogue
    # rather than clustered at one end, where one vendor's block would supply
    # every case and the `catalogue` claim would cover one source.
    step = max(total // hits, 1)
    sampled: list[str] = []
    seen: set[str] = set()
    for position, row in enumerate(rows.find({}, {"smiles": 1}).sort("smiles", 1)):
        if position % step:
            continue
        smiles = row.get("smiles")
        # Duplicates are rows, not molecules: the same compound appears once
        # per catalogue that sells it, and a corpus that listed it twice would
        # weight it twice.
        if isinstance(smiles, str) and smiles and smiles not in seen:
            seen.add(smiles)
            sampled.append(smiles)
        if len(sampled) >= hits:
            break

    absent: list[str] = []
    for smiles in sampled:
        if len(absent) >= misses:
            break
        for mangled in _mangles(smiles):
            if mangled in seen or rows.find_one({"smiles": mangled}, {"_id": 1}):
                continue  # it is a real row: it would be a hit, not a miss
            absent.append(mangled)
            seen.add(mangled)
            break

    molecules = sampled + absent
    if not absent:
        raise Broken(
            "no mangle of any sampled molecule was absent from the catalogue, so the corpus "
            "is all hits and the comparison would refuse it"
        )
    # Named by what it holds, not only by what it was drawn from. The seed
    # digest says which catalogue; it does not say which 250 molecules, so two
    # sampling rules over one catalogue wrote the same filename and the second
    # overwrote the first while every checkpoint kept pointing at the name.
    digest = hashlib.sha256("\n".join(molecules).encode()).hexdigest()[:12]
    path = work_path("pricer-corpus", key, digest, suffix=".txt")
    path.write_text("\n".join(molecules) + "\n")
    note(
        sampled=len(sampled), absent=len(absent), rows=total, step=step,
        corpus=str(path), digest=digest,
    )
    return Drawn(
        path=str(path),
        digest=digest,
        count=len(molecules),
        hits=len(sampled),
        molecules=molecules,
        sampled=sampled,
    )


def _mangles(smiles: str) -> list[str]:
    """Spellings of the same characters that a catalogue is unlikely to hold.

    Not valid chemistry and not meant to be: the pricer does not parse, it
    matches strings, so what is wanted is a string near a real one. A
    lowercase aromatic turned upper, a ring closure renumbered, a trailing
    atom dropped.
    """
    out = [
        smiles.replace("c", "C", 1) if "c" in smiles else "",
        smiles.replace("1", "9", 1) if "1" in smiles else "",
        smiles + "C",
        "C" + smiles,
    ]
    return [m for m in out if m and m != smiles]


@stage("pricer-upstream-{commit}-{corpus}", checkpoint=True, uses_stack=False, reads=True)
def upstream_answers(
    start: Seeded,
    commit: str,
    corpus: str,
    molecules: tuple[str, ...],
    catalogue: str,
    sources: list[str] | None,
) -> str:
    """Ask the gateway, molecule by molecule, the way MCTS asks.

    One request per molecule rather than `lookup_smiles_list`, because the
    list route is a different query — a `$match` with `$in` and a `$group`
    that sorts by `smiles` then `ppg` — and MCTS does not use it.
    `create_chemical_node` calls the single lookup once per chemical, so that
    is the behaviour the port has to match. The list route is a separate claim
    nobody needs yet.
    """
    wait_until_up(start.modules)
    port = start.ports.get("gateway", 9100)
    cases = []
    for smiles in molecules:
        answer = _lookup(port, smiles, sources)
        if answer is None:
            # What `PricerAPI` makes of an empty body: not found, no
            # properties, and so not purchasable.
            cases.append(pricer.Case(smiles=smiles, ppg=pricer.MISSING, buyable=False))
            continue
        raw = answer.get("ppg")
        source = answer.get("source")
        price = pricer.as_price(raw)
        if price is None or not isinstance(source, str):
            # `PricerResponse(**response)` would raise, and `PricerAPI`
            # catches everything and answers 0.0 — so upstream's own answer
            # for this row is "not purchasable", however the row reads.
            cases.append(
                pricer.Case(
                    smiles=smiles, ppg=pricer.MISSING, buyable=False, rows=1, unreadable=True
                )
            )
            continue
        cases.append(
            pricer.Case(
                smiles=smiles,
                ppg=price,
                buyable=pricer.buyable(price),
                source=source,
                price_is_a_string=isinstance(raw, str),
            )
        )
    recording = pricer.Recording(
        arm="upstream-service", catalogue=catalogue, sources=sources, cases=cases
    )
    path = work_path("pricer-upstream", corpus, commit)
    path.write_text(json.dumps(recording.as_json(), indent=2))
    note(arm=recording.arm, molecules=len(cases), found=recording.found, missed=recording.missed)
    return str(path)


@stage("pricer-rules-{commit}-{corpus}", checkpoint=True, uses_stack=False, reads=True)
def rules_answers(
    start: Seeded,
    commit: str,
    corpus: str,
    molecules: tuple[str, ...],
    catalogue: str,
    sources: list[str] | None,
) -> str:
    """Apply `pricer.priced` to the rows Mongo yields, in cursor order.

    **In cursor order, deliberately unsorted.** `MongoPricer.lookup_smiles`
    does `min(cursor, ...)` over a plain `find`, and `min` keeps the first of
    the equal minima, so on a tie the answer is whichever row the cursor gave
    first. Sorting here would be tidier and would disagree with upstream on
    every molecule two catalogues price alike.
    """
    from pymongo import MongoClient

    wait_until_up(start.modules)
    client: MongoClient = MongoClient(MONGO, serverSelectionTimeoutMS=30_000)
    collection = client["askcos"]["buyables"]
    query_source = {"source": {"$in": sources}} if sources is not None else {}

    cases = []
    for smiles in molecules:
        rows = list(collection.find({"smiles": smiles, **query_source}))
        cases.append(pricer.priced(smiles, rows))
    recording = pricer.Recording(arm="rules", catalogue=catalogue, sources=sources, cases=cases)
    path = work_path("pricer-rules", corpus, commit)
    path.write_text(json.dumps(recording.as_json(), indent=2))
    note(
        arm=recording.arm,
        molecules=len(cases),
        found=recording.found,
        missed=recording.missed,
        ties=recording.ties,
    )
    return str(path)


@stage(
    "buyables-parquet-{key}",
    checkpoint=True,
    uses_stack=False,
    reads=True,
    # `stages` as well as `buyables`: it decides *where* the files land, and
    # run 45 failed because that moved without the fingerprint moving.
    code=(buyables, stages),
)
def converted(start: Seeded, key: str, files: tuple[tuple[str, str], ...]) -> Converted:
    """Build the catalogue the port reads, from the files Mongo was seeded from.

    The same bytes, read by the same parser (`seed.documents`) and collapsed
    by the same rule (upsert on `_id`, last writer wins, in load order), so
    that a difference between the file and the collection is a difference in
    the *conversion* and cannot be a difference in what was converted. `key`
    is the seed digest, which is why both arms may claim the same catalogue.

    `code=(buyables,)` because the fingerprint has to include the conversion:
    this stage's own source would not change if the collapse rule did.
    """
    root = data_root()
    # Only the files that load into `buyables`, and the collection says which
    # rather than the path. Run 42 was handed the whole profile and refused:
    # `historian.bkms_metabolic.json.gz` carries no `_id` on any of its 12,796
    # documents (`seed.py` says so, and says why that is fine for a plain
    # insert), so the upsert guard fired on a file that has no business here.
    # The caller selects too, so that the fingerprint names the right files;
    # this is the second lock, for the profile nobody has written yet.
    wrong = [name for name, _ in files if _loads_into(name) != pricer.COLLECTION]
    if wrong:
        raise Broken(
            f"{', '.join(wrong)} does not load into {pricer.COLLECTION}, so it is not part of "
            f"the catalogue the pricer reads. Select by the dataset's collection, not by its "
            f"path: the conversion's upsert rule is upstream's rule for *this* collection and "
            f"means nothing for the others."
        )
    ordered = [(name, root / name) for name, _ in files]
    if not ordered:
        raise Broken(
            f"the profile named no buyables files, so the catalogue would be empty and every "
            f"molecule unpurchasable. This experiment is about the catalogue: run it with a "
            f"priced profile ({', '.join(sorted(datasets.PROFILES))})."
        )
    out = catalogue_path(key)
    rows, census = buyables.collapse(ordered)
    path = buyables.write(rows, out)
    # And the file a visitor fetches, which is the same rows without the
    # columns only this comparison reads. Compared rather than argued: see
    # `buyables.projects`.
    slim = buyables.write(rows, catalogue_path(key, "buyables-slim"), columns=buyables.ANSWER)
    projection = buyables.projects(path, slim)
    if not projection.agrees:
        raise Broken(
            f"the slim catalogue is not the full one with columns dropped: "
            f"{projection.differ} row(s) differ of {projection.full_rows}. It is built from the "
            f"same rows by the same writer, so a difference here is the writer's and the full "
            f"file cannot be trusted either."
        )
    note(
        parquet=str(path),
        rows=census.rows,
        replaced=census.replaced,
        megabytes=f"{path.stat().st_size / 1e6:.1f}",
        slim_megabytes=f"{slim.stat().st_size / 1e6:.1f}",
        unpriced=census.unpriced,
        empty_smiles=census.empty_smiles,
    )
    return Converted(
        path=str(path),
        rows=census.rows,
        bytes=path.stat().st_size,
        census=census.as_json(),
        slim=str(slim),
        slim_bytes=slim.stat().st_size,
        projection=projection.as_json(),
    )


@stage("buyables-match-{key}", checkpoint=True, uses_stack=False, reads=True, code=(buyables,))
def catalogue_matches(start: Seeded, key: str, parquet: str) -> Matched:
    """Every row of the file against every row of the collection, by `_id`.

    The whole catalogue, not a corpus, because here the whole thing is
    affordable: both sides are local and a row reduces to two eight-byte
    digests. A corpus would be a weaker claim for no saving, and it would miss
    the failure that matters most by construction — a corpus drawn *from the
    catalogue* cannot contain a row the conversion never wrote, so the
    comparison that is cheap to do badly is exactly the one that cannot see a
    dropped row.

    Two claims, kept apart: the fields the pricer answers with (`smiles`,
    `ppg`, `source`) and the fields it carries but the search never reads
    (`lead_time`, `properties`). A difference in the second is reported as
    itself rather than as a disagreement about a price.
    """
    from pymongo import MongoClient

    wait_until_up(start.modules)
    client: MongoClient = MongoClient(MONGO, serverSelectionTimeoutMS=30_000)
    collection = client["askcos"]["buyables"]
    wanted = {field: 1 for field in (*buyables.ANSWER, *buyables.CARRIED)}
    mongo = buyables.digests(collection.find({}, wanted))
    file = buyables.digests(buyables.rows_of(_written(parquet, "the converted catalogue")))
    difference = buyables.differences(mongo, file)
    note(
        collection=difference.collection_rows,
        file=difference.file_rows,
        only_in_collection=difference.only_in_collection,
        only_in_file=difference.only_in_file,
        answers_differ=difference.answers_differ,
        carried_differs=difference.carried_differs,
    )
    return Matched(difference=difference.as_json(), agrees=difference.agrees)


@stage(
    "pricer-parquet-{commit}-{corpus}",
    checkpoint=True,
    uses_stack=False,
    reads=True,
    code=(buyables,),
)
def parquet_answers(
    start: Seeded,
    commit: str,
    corpus: str,
    molecules: tuple[str, ...],
    parquet: str,
    catalogue: str,
    sources: list[str] | None,
) -> str:
    """The third arm: the port's catalogue, asked the way MCTS asks.

    **`pricer.priced` on purpose, the same function the `rules` arm uses.**
    That makes this arm differ from `rules` in exactly one thing — where the
    rows came from — so a disagreement is attributable to the file or to the
    query against it, and not to a second transcription of upstream's
    `lookup_smiles`. The lookup rules themselves are already claimed, against
    the service, by the `rules` arm.

    What this exercises beyond `catalogue_matches`: the query path. Predicate
    pushdown on a sorted `smiles` column, row-group pruning, and string
    equality as Parquet does it rather than as Mongo does it. The data being
    identical does not make the *question* identical.
    """
    _written(parquet, "the converted catalogue")
    cases = []
    for smiles in molecules:
        cases.append(pricer.priced(smiles, buyables.matching(parquet, smiles, sources)))
    recording = pricer.Recording(arm="parquet", catalogue=catalogue, sources=sources, cases=cases)
    path = work_path("pricer-parquet", corpus, commit)
    path.write_text(json.dumps(recording.as_json(), indent=2))
    note(
        arm=recording.arm,
        molecules=len(cases),
        found=recording.found,
        missed=recording.missed,
        ties=recording.ties,
    )
    return str(path)


@stage(
    "pricer-port-{commit}-{corpus}",
    checkpoint=True,
    uses_stack=False,
    reads=True,
)
def port_answers(
    start: Seeded,
    commit: str,
    corpus: str,
    molecules: tuple[str, ...],
    parquet: str,
    catalogue: str,
    sources: list[str] | None,
) -> str:
    """The fourth arm: **the implementation**, not a transcription of it.

    DuckDB-WASM over the same Parquet file, and `modules/pricer` — the Rust
    crate — deciding what the rows mean. `nix run .#pricer-run`, the same
    entry point a person can run by hand, so what is judged here is the code
    the tab will carry rather than a Python restatement of its intent.

    This is the arm the page's "the port does not exist" sentence was waiting
    for, and what separates it from the `parquet` arm is which *rules* ran:
    `parquet` is `pricer.priced` over rows read by pyarrow, this is
    `pricer::priced` over rows read by SQL. So the pair of them bracket the
    port: if `parquet` confirms and this refutes, the file is right and the
    implementation is wrong, which is a much shorter thing to go and read.

    **What this needs that the other arms do not**: a nix build, and therefore
    an attached client, and therefore `extensions.duckdb.org` on that client's
    outbound allowlist -- because Parquet is an extension at this duckdb-wasm
    version and the engine's pin includes it. A run that has neither fails
    here with a fetch error rather than with a difference, which is the right
    way round: no claim is made about the port until the port actually ran.

    The corpus is written out here from the molecules this stage was handed,
    rather than taking a path from somewhere else. The runner needs a file and
    a file is a name; naming it after content that is already in this stage's
    fingerprint is what keeps run 42's mistake from coming back by a different
    door.
    """
    _written(parquet, "the converted catalogue")
    listing = work_path("pricer-corpus-port", corpus, commit, suffix=".txt")
    listing.write_text("\n".join(molecules) + "\n")
    answers = work_path("pricer-port", corpus, commit, suffix=".jsonl")
    # `[]` rather than the empty string, because the runner cannot tell "every
    # source" from "no source" otherwise -- and they are opposite answers.
    wanted = "[]" if sources == [] else ",".join(sources or [])
    printed = run_fetching(
        f"nix run .#pricer-run -- {parquet} {listing} {answers} {wanted}",
        what="asking the ported pricer, through DuckDB-WASM, about every molecule",
    )
    for line in printed.splitlines():
        if line.startswith("pricer: engine"):
            # The engine's load time and the query's, printed while the
            # numbers are free. Not a performance claim: the page has not been
            # measured, and PLAN.md's phase 3 says which measurement would
            # reopen the decision to use DuckDB here at all.
            note(timings=line.removeprefix("pricer: ").strip())
    cases = [pricer.Case(**json.loads(line)) for line in answers.read_text().splitlines() if line]
    _in_order(cases, molecules, "the ported pricer")
    recording = pricer.Recording(arm="port", catalogue=catalogue, sources=sources, cases=cases)
    path = work_path("pricer-port-recording", corpus, commit)
    path.write_text(json.dumps(recording.as_json(), indent=2))
    note(
        arm=recording.arm,
        molecules=len(cases),
        found=recording.found,
        missed=recording.missed,
        ties=recording.ties,
    )
    return str(path)


def _in_order(cases: list[pricer.Case], molecules: tuple[str, ...], who: str) -> None:
    """Refuse answers that are not one per molecule, in the order asked.

    Both runner arms write a file and both are read positionally, so a batch
    reshaped anywhere between the corpus and the file would hand the comparison
    a record whose nth answer is about some other molecule — which reads as a
    disagreement about chemistry rather than as a bug in the plumbing.
    """
    if len(cases) != len(molecules):
        raise Broken(
            f"{who} answered a different number of molecules than it was asked about: "
            f"{len(cases)} answers for {len(molecules)} molecules"
        )
    for case, smiles in zip(cases, molecules, strict=True):
        if case.smiles != smiles:
            raise Broken(
                f"{who}'s answers are not in the order they were asked: "
                f"expected {smiles!r}, got {case.smiles!r}"
            )


@stage(
    "pricer-tab-{commit}-{corpus}",
    checkpoint=True,
    uses_stack=False,
    reads=True,
)
def tab_answers(
    start: Seeded,
    commit: str,
    corpus: str,
    molecules: tuple[str, ...],
    parquet: str,
    catalogue: str,
    sources: list[str] | None,
) -> str:
    """The fifth arm: **the implementation in a tab**, which is where it ships.

    The same Parquet file and the same Rust crate as the `port` arm, and three
    differences from it, all of them the point:

    - the **async** DuckDB API, with the engine in a worker, rather than the
      blocking one that needs no worker and only exists for node;
    - the parquet extension **installed from the page's own origin**, because a
      browser has no HOME-shaped directory for DuckDB to search;
    - the catalogue arriving as 5.42 MB **over HTTP**, registered as a buffer.

    Nothing else changes: `nix/pricer/catalogue.mjs` is the same file both arms
    import, which is what makes the pair readable. If `port` confirms and this
    refutes, the difference is in one of those three things and not in the SQL
    or the rules.

    `source` is not filtered here. The page's panel asks the catalogue for
    every source, as MCTS does with `buyables_source` unset, and an arm that
    quietly took the filter would make the comparison's `sources` field a
    fiction. A run that sets one gets the parameter refused rather than
    ignored.

    **What this needs that the other arms do not**: chromium, hence a Linux
    fermenter — `nix run .#browser-pricer` is Linux-only, for the same reason
    the retro page's headless arm is.
    """
    if sources is not None:
        raise Broken(
            "the tab arm asks the catalogue for every source; it has no way to pass "
            f"a `source` filter to the page, and {sources!r} would be silently dropped"
        )
    _written(parquet, "the converted catalogue")
    listing = work_path("pricer-corpus-tab", corpus, commit, suffix=".txt")
    listing.write_text("\n".join(molecules) + "\n")
    answered = work_path("pricer-tab", corpus, commit)
    run_fetching(
        f"nix run .#browser-pricer -- {answered} {parquet} {listing}",
        what="asking the pricer in a headless tab about every molecule",
    )
    reported = json.loads(answered.read_text())
    note(
        duckdb=reported.get("duckdb_version"),
        catalogue_rows=reported.get("catalogue_rows"),
        megabytes=f"{(reported.get('catalogue_bytes') or 0) / 1e6:.2f}",
        timings=reported.get("ms"),
        why="read from the page, which counted the rows in the file it downloaded",
    )
    cases = [pricer.Case(**answer) for answer in reported["answers"]]
    _in_order(cases, molecules, "the pricer in a tab")
    recording = pricer.Recording(arm="tab", catalogue=catalogue, sources=sources, cases=cases)
    path = work_path("pricer-tab-recording", corpus, commit)
    path.write_text(json.dumps(recording.as_json(), indent=2))
    note(
        arm=recording.arm,
        molecules=len(cases),
        found=recording.found,
        missed=recording.missed,
        ties=recording.ties,
    )
    return str(path)


@stage("pricer-ties-{key}-{corpus}", checkpoint=True, uses_stack=False, reads=True)
def tied(start: Seeded, key: str, corpus: str, molecules: tuple[str, ...]) -> Ambiguous:
    """Which corpus molecules the catalogue prices ambiguously.

    A property of the catalogue, read once and applied to both arms — see
    `pricer.with_ties` for what happens when it is left to the arms instead.
    Two or more rows sharing the lowest price means `min` over an unsorted
    cursor decides the answer by arrival, so `source` for those molecules is
    Mongo's storage layout and no claim can be made about it.
    """
    from pymongo import MongoClient

    wait_until_up(start.modules)
    client: MongoClient = MongoClient(MONGO, serverSelectionTimeoutMS=30_000)
    collection = client["askcos"]["buyables"]
    ambiguous = []
    for smiles in molecules:
        rows = list(collection.find({"smiles": smiles}, {"ppg": 1}))
        if pricer.tie_is_arbitrary(rows):
            ambiguous.append(smiles)
    note(tied=len(ambiguous), why="the lowest price is shared, so `source` is the cursor's order")
    return Ambiguous(molecules=ambiguous)


@stage("pricer-spellings-{key}", checkpoint=True, uses_stack=False, reads=True)
def spellings(start: Seeded, key: str, sampled: tuple[str, ...]) -> Reachable:
    """How many sampled catalogue rows are stored as upstream's RDKit spells them.

    Not a comparison between arms: a reading of the data both arms share. MCTS
    looks molecules up by the canonical SMILES its own RDKit produced, so a
    row stored in any other spelling is **unreachable for upstream too** — a
    fragility to mirror, not to fix, and one the port cannot be blamed for.
    The number bounds how much of the catalogue the search can ever reach, and
    nothing else here measures it.

    Upstream's own RDKit, through the gateway's `/api/pricer/lookup-smiles`
    with `canonicalize=True`: the wrapper then canonicalises with
    `Chem.MolToSmiles(mol, isomericSmiles=True)`, the same call MCTS makes on
    its target, and answers for the canonical form. So a row whose stored
    spelling is not canonical answers for a *different* string than the one
    asked about, or does not answer at all.
    """
    wait_until_up(start.modules)
    port = start.ports.get("gateway", 9100)
    canonical = unreachable = 0
    examples: list[dict[str, str]] = []
    # The sampled rows, not the corpus: the corpus is padded with mangles that
    # are absent on purpose, and counting those as unreachable would report
    # the padding as a finding about the catalogue. Run 38 did exactly that --
    # 50 unreachable, which were the 50 deliberate misses.
    for smiles in sampled:
        answer = _lookup(port, smiles, None, canonicalize=True)
        if answer is None:
            # Asked with canonicalisation on and nothing came back: either
            # RDKit could not read it (the wrapper falls back to the raw
            # string, which is in the catalogue, so this cannot be a parse
            # failure of a sampled row) or the canonical form is a string the
            # catalogue does not hold.
            unreachable += 1
            if len(examples) < 10:
                examples.append({"stored": smiles, "answered": ""})
            continue
        answered = answer.get("smiles")
        if answered == smiles:
            canonical += 1
        else:
            unreachable += 1
            if len(examples) < 10:
                examples.append({"stored": smiles, "answered": str(answered)})
    note(canonical=canonical, unreachable=unreachable)
    return Reachable(canonical=canonical, unreachable=unreachable, examples=examples)


def _lookup(
    port: int,
    smiles: str,
    sources: list[str] | None,
    *,
    canonicalize: bool = False,
    timeout: float = 120,
) -> dict | None:
    """One `/api/pricer/lookup-smiles`, as `PricerAPI` sends it.

    A POST whose arguments are **query parameters**, which is upstream's own
    doing: `self.session.post(url=url, params=input)`. Sent the same way here
    so that what is recorded is the answer to the request MCTS makes, not to a
    tidier one.
    """
    query: list[tuple[str, str]] = [
        ("smiles", smiles),
        ("canonicalize", "true" if canonicalize else "false"),
    ]
    for source in sources or []:
        query.append(("source", source))
    url = f"http://127.0.0.1:{port}/api/pricer/lookup-smiles?{urllib.parse.urlencode(query)}"
    request = urllib.request.Request(url, data=b"", method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 (loopback)
            body = json.loads(response.read() or b"null")
    except urllib.error.HTTPError as exc:
        raise Broken(
            f"the gateway refused a pricer lookup: {exc.code} {exc.read()[:400]!r}"
        ) from exc
    # The gateway wraps a util's answer the way it wraps a module's.
    if isinstance(body, dict) and "result" in body:
        body = body["result"]
    if not body:
        return None  # `if not response: return 0.0, None`, as PricerAPI reads it
    return body if isinstance(body, dict) else None


# -- the experiment -----------------------------------------------------------


@experiment()
def pricer_matches(x: FlowExperiment, p: Params) -> dict[str, object]:
    """Record upstream's pricer and the rules written for the port, and judge them."""
    commit = stack.pushed_commit(REPO)
    modules = tuple(m.strip() for m in p.modules.split(",") if m.strip())
    sources = _sources(p)
    x.note(
        commit=commit,
        profile=p.profile,
        modules=", ".join(modules),
        hits=p.hits,
        misses=p.misses,
        sources=", ".join(sources) if sources else "every source",
        arch=arch(),
    )

    checked = comparison_works(commit)

    deployed = upstream_up(stack.stack_key(REPO, list(modules)), modules)
    names = [d.name for d in datasets.wanted(None, p.profile)]
    found = present(names)
    key = seed_key(found)
    x.note(seed_key=key, profile=p.profile)
    ready = seeded(deployed, key, p.profile, tuple(found))
    x.note(buyables=ready.collections.get("askcos.buyables"), documents=ready.documents)

    drawn = corpus(ready, key, p.hits, p.misses)
    # The molecules, passed on rather than the path to them: see `Drawn`.
    asked = tuple(drawn.molecules)
    x.note(corpus=drawn.path, corpus_digest=drawn.digest, molecules=drawn.count, hits=drawn.hits)

    service = upstream_answers(ready, commit, drawn.digest, asked, key, sources)
    rules = rules_answers(ready, commit, drawn.digest, asked, key, sources)

    # A property of the catalogue, read once and stamped on both arms. The
    # service cannot know it -- it returns one row and never says how many
    # matched -- so leaving it to the arms made the `catalogue` claim cover
    # different molecules on each side, which is run 38's refutation.
    ambiguous = set(tied(ready, key, drawn.digest, asked).molecules)
    x.note(tied=len(ambiguous), why="left out of the `catalogue` claim, on both arms alike")

    reach = spellings(ready, key, tuple(drawn.sampled))
    x.note(
        canonical_rows=reach.canonical,
        unreachable_rows=reach.unreachable,
        why="a row upstream's own RDKit spells differently is unreachable for upstream too",
    )

    # The port's catalogue: built from the files the seed loaded, compared
    # against the collection row for row, then asked the corpus.
    catalogue = converted(ready, key, _catalogue_files(found))
    x.note(
        parquet=catalogue.path,
        parquet_rows=catalogue.rows,
        megabytes=f"{catalogue.bytes / 1e6:.1f}",
        slim=catalogue.slim,
        slim_megabytes=f"{catalogue.slim_bytes / 1e6:.1f}",
        why="the port's catalogue, from the same bytes the seed loaded",
    )
    rowwise = catalogue_matches(ready, key, catalogue.path)
    x.note(
        catalogue_agrees=rowwise.agrees,
        **{k: v for k, v in rowwise.difference.items() if k != "examples"},
    )
    # The *slim* file, because that is the one the page will read. The full
    # one's extra columns are for `catalogue_matches`, and an arm that read
    # them would be claiming something about a file nobody downloads.
    parquet = parquet_answers(
        ready, commit, drawn.digest, asked, catalogue.slim, key, sources
    )
    # And the implementation itself, over the same file: DuckDB-WASM and the
    # Rust crate, through the same entry point a person would run.
    port = port_answers(ready, commit, drawn.digest, asked, catalogue.slim, key, sources)
    # And the same implementation where it ships: a headless tab, the engine in
    # a worker, the catalogue over HTTP. Only when no `source` filter is asked
    # for -- the page has no way to take one, and `tab_answers` refuses rather
    # than quietly answering a different question.
    tab = (
        tab_answers(ready, commit, drawn.digest, asked, catalogue.slim, key, None)
        if sources is None
        else None
    )
    if tab is None:
        x.note(tab="skipped", why="the page asks for every source and this run filters by one")

    def judged(a: str, b: str) -> compare.PricerComparison:
        return compare.judge_pricer(
            pricer.with_ties(pricer.Recording(**json.loads(Path(a).read_text())), ambiguous),
            pricer.with_ties(pricer.Recording(**json.loads(Path(b).read_text())), ambiguous),
            tolerance=p.tolerance,
        )

    comparison = judged(service, rules)
    for judgement in comparison.judgements:
        x.note(claim=f"{judgement.verdict}: {judgement.prediction}", why=judgement.why)

    # The claim about the *file*: upstream's own service against the rules
    # applied to the Parquet the tab will read.
    filed = judged(service, parquet)
    for judgement in filed.judgements:
        x.note(file=f"{judgement.verdict}: {judgement.prediction}", why=judgement.why)

    # The claim about the *implementation*: upstream's own service against
    # DuckDB-WASM and `modules/pricer`. The two together say where a
    # difference is -- the file, or the code that reads it.
    ported = judged(service, port)
    for judgement in ported.judgements:
        x.note(port=f"{judgement.verdict}: {judgement.prediction}", why=judgement.why)

    # The claim about the **tab**: upstream's own service against the page a
    # visitor would open. Judged against the service rather than against the
    # `port` arm, so that a confirmed tab is a statement about upstream and not
    # about node agreeing with a browser.
    tabbed = judged(service, tab) if tab is not None else None
    for judgement in tabbed.judgements if tabbed is not None else []:
        x.note(tab=f"{judgement.verdict}: {judgement.prediction}", why=judgement.why)

    return {
        "comparison_checked": checked,
        "corpus": drawn.model_dump(exclude={"sampled", "molecules"}),
        "arms": {
            "upstream-service": service,
            "rules": rules,
            "parquet": parquet,
            "port": port,
            **({"tab": tab} if tab is not None else {}),
        },
        "reachability": reach.model_dump(),
        "catalogue": catalogue.model_dump(),
        "catalogue_matches": rowwise.model_dump(),
        "comparison": comparison.as_json(),
        # Renamed in the run that first had a fourth arm: what used to be
        # `port_comparison` is the *file* against the service, and
        # `port_comparison` is now the implementation against it. A run before
        # that one reports the older meaning under the older name.
        "file_comparison": filed.as_json(),
        "port_comparison": ported.as_json(),
        "tab_comparison": tabbed.as_json() if tabbed is not None else None,
        "verdict": comparison.verdict,
        "file_verdict": filed.verdict,
        "port_verdict": ported.verdict,
        "tab_verdict": tabbed.verdict if tabbed is not None else "skipped",
        "params": dataclasses.asdict(p),
    }
