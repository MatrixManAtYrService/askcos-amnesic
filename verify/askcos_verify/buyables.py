"""The buyables catalogue as the port will read it: Parquet, built from the
same four files Mongo is seeded from.

The pricer is the search's terminating condition, so the port's catalogue has
to hold what upstream's collection holds — not approximately, exactly. This
module is the conversion, and it is written to make the places a difference
could enter visible rather than convenient:

- **The collapse is upstream's, not ours.** `deploy.sh` drops `buyables`,
  loads the first of four files, then upserts the other three into it; an
  upsert without `--upsertFields` matches on `_id`, so the same `_id` seen
  twice means the **last writer wins**. Upstream's `_id` is a sha256 over the
  compound and the vendor, so a compound two catalogues sell gets two rows on
  purpose and only a genuine duplicate collapses. `seed.py` reproduces that
  for Mongo; this reproduces the same thing into a file, reading the files
  with `seed.documents` so that *how the bytes are parsed* cannot differ
  between the two.

- **Two passes, so the winner is known before a row is written.** The first
  pass learns which (file, position) survives for each `_id`; the second
  emits only those. A one-pass build would have to hold every document to
  overwrite the losers, and the point of streaming the largest file is not to.

- **Row order is ours and is not claimed to be Mongo's.** Rows are sorted by
  `smiles`, and within a molecule by `arrival` — the position its `_id` was
  first seen across the files in load order. That makes the file deterministic
  and the lowest-price tie resolvable the same way twice. It is *not* Mongo's
  cursor order: `MongoPricer.lookup_smiles` is `min` over an unsorted `find`,
  so on a tie upstream answers with whichever row its storage layout yielded,
  which is not a thing a file can reproduce. The tie is therefore excluded
  from the `catalogue` claim on both arms alike — see
  `docs/equivalence/pricer.md` — and `arrival` is here so that what the port
  does instead is written down rather than incidental.

- **`ppg` is float64 and a row that is not a number is refused.** Upstream
  would pass a string price through to the tree (`PricerResponse` validates
  one, because pydantic's lax mode coerces, and the caller then reads the
  price from the raw body) where it is terminal via `bool("1.0")` and fatal to
  `rxn["ppg"] < chem["ppg"]` later. A column cannot be faithful to that and
  numeric at once, so the build stops and says how many rows it was, rather
  than coercing silently. Measured over all four files: none (`census`).

- **`properties` is carried as its JSON text.** Upstream stores a list of
  single-key objects and nothing on the default search path reads it; the
  criteria that would (`max_scscore`, `min_history`, `property_criteria`) are
  off. Carrying the text keeps those reachable later without a schema
  decision now, and keeps this conversion lossless.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

from askcos_verify import seed

#: The column a lookup matches against, exactly; the pricer's `KEY` is this
#: one. It is defined here so that building the catalogue needs nothing the
#: pricer's comparison does: the site's build makes the catalogue (`nix/data`).
KEY = "smiles"

#: The schema's columns, in order. `_id`, `file` and `arrival` are not what
#: the pricer reads; they are what makes a difference against Mongo
#: attributable to a row rather than to a count.
COLUMNS = ("smiles", "ppg", "source", "lead_time", "properties", "_id", "file", "arrival")

#: Rows per Parquet row group. PLAN wants this chosen by measurement for the
#: browser (10-50 MB suits a scan, a point lookup may want smaller); until
#: that measurement exists this is a plain default, and it is a parameter so
#: the measurement does not need a code change.
ROW_GROUP = 50_000


class BuildError(RuntimeError):
    pass


@dataclasses.dataclass(frozen=True)
class Census:
    """What the files held, and what the conversion had to decide.

    Every field here is a place the port could silently differ from upstream,
    counted so that it has to be read rather than assumed. `unpriced` and
    `unnamed` are rows upstream keeps and answers from; they are counted, not
    dropped.
    """

    #: Documents read per file, in load order.
    read: list[tuple[str, int]]
    #: Rows in the catalogue after the collapse.
    rows: int
    #: Documents whose `_id` a later document replaced.
    replaced: int
    #: Documents with no `_id` at all. `mongoimport` inserts these and Mongo
    #: invents a key, so they cannot be matched against Mongo by id and the
    #: build refuses rather than guess. Measured: none.
    unkeyed: int
    #: Rows whose `ppg` is neither int nor float (a string, a bool, null,
    #: absent). The build refuses these: see the module docstring.
    unpriced: int
    #: Rows whose `smiles` is the **empty string**, which upstream keeps and
    #: answers from. Measured: three, in `buyables.json.gz`, priced 100, 15
    #: and 94 — so upstream's catalogue sells the empty molecule for 15, and
    #: `lookup_smiles("")` returns it, since `canonicalize("")` is `""` and
    #: the `or smiles` fallback keeps it. Nothing a search asks about is
    #: empty, so they are unreachable in practice; they are **carried
    #: anyway**, because the port's job is to answer as upstream answers and a
    #: dropped row is a disagreement waiting for the one caller that asks.
    empty_smiles: int
    #: Rows whose `smiles` is not a string at all. Refused: a lookup key that
    #: is a number or a list is not a thing this conversion should invent a
    #: spelling for. Measured: none.
    unnamed: int
    #: Rows whose `ppg` arrived as an integer rather than a float. Harmless —
    #: float64 represents every one of them exactly — but worth knowing,
    #: because Mongo keeps the int and so a type comparison against the
    #: collection would differ where a value comparison does not.
    integral: int
    #: Molecules the catalogue lists more than once.
    duplicated: int

    def as_json(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def collapse(files: Sequence[tuple[str, Path | str]]) -> tuple[list[tuple], Census]:
    """The rows Mongo would hold, in `arrival` order, plus what it took.

    `files` is (name, path) in **load order**, which is the order
    `datasets.PROFILES` lists them and the order `deploy.sh` loads them. Any
    other order is a different catalogue wherever an `_id` repeats.
    """
    winner: dict[str, tuple[int, int]] = {}
    arrival: dict[str, int] = {}
    read: list[tuple[str, int]] = []
    replaced = unkeyed = 0

    for file_index, (name, path) in enumerate(files):
        count = 0
        for position, document in enumerate(seed.documents(path)):
            count += 1
            key = document.get("_id")
            if not isinstance(key, str):
                unkeyed += 1
                continue
            if key in winner:
                replaced += 1
            else:
                arrival[key] = len(arrival)
            winner[key] = (file_index, position)
        read.append((name, count))

    if unkeyed:
        raise BuildError(
            f"{unkeyed} of the buyables documents have no `_id`. `mongoimport --mode upsert` "
            f"inserts those and Mongo invents a key, so they exist in the collection under an "
            f"id this build cannot know, and no row-for-row comparison against Mongo can "
            f"account for them. Decide what the port should do with them before loading them."
        )

    rows: list[tuple] = []
    unpriced = unnamed = empty = integral = 0
    for file_index, (name, path) in enumerate(files):
        for position, document in enumerate(seed.documents(path)):
            key = document["_id"]
            if winner.get(key) != (file_index, position):
                continue  # a later document replaced it, as the upsert does
            smiles = document.get("smiles")
            price = document.get("ppg")
            if not isinstance(smiles, str):
                unnamed += 1
                continue
            if not smiles:
                empty += 1  # kept: see `Census.empty_smiles`
            if isinstance(price, bool) or not isinstance(price, (int, float)):
                unpriced += 1
                continue
            if isinstance(price, int):
                integral += 1
            rows.append(
                (
                    smiles,
                    float(price),
                    _text(document.get("source")),
                    _text(document.get("lead_time")),
                    json.dumps(document.get("properties"), separators=(",", ":")),
                    key,
                    name,
                    arrival[key],
                )
            )

    if unpriced or unnamed:
        raise BuildError(
            f"{unpriced} row(s) price a molecule with something that is not a number, and "
            f"{unnamed} key one with something that is not a string. Upstream keeps both and "
            f"answers from them — a string price reaches the tree as a string, terminal via "
            f"`bool(ppg)` and fatal to `rxn['ppg'] < chem['ppg']` later — so dropping them here "
            f"would make the port disagree about exactly the rows that are hardest to read "
            f"backwards, while a float64 column cannot hold them. Both read zero over all four "
            f"files, so this is a guard that has been checked rather than a hedge: if it fires, "
            f"the files have changed and the behaviour has to be encoded before they load."
        )

    seen: set[str] = set()
    twice: set[str] = set()
    for row in rows:
        (twice if row[0] in seen else seen).add(row[0])

    census = Census(
        read=read,
        rows=len(rows),
        replaced=replaced,
        unkeyed=unkeyed,
        unpriced=unpriced,
        empty_smiles=empty,
        unnamed=unnamed,
        integral=integral,
        duplicated=len(twice),
    )
    return rows, census


def _text(value: object) -> str:
    """A string column, with upstream's own empty string for a missing value.

    `lead_time` is `""` throughout three of the four files, so a null and an
    empty string are not distinguishable in anything the search reads; making
    the column non-nullable keeps the port from having two spellings of
    nothing.
    """
    return value if isinstance(value, str) else ""


def sorted_rows(rows: list[tuple]) -> list[tuple]:
    """By `smiles`, then by `arrival`. See the module docstring on order."""
    return sorted(rows, key=lambda row: (row[0], row[7]))


def write(
    rows: list[tuple],
    path: Path | str,
    *,
    columns: tuple[str, ...] = COLUMNS,
    row_group: int = ROW_GROUP,
) -> Path:
    """Write the sorted rows as one Parquet file.

    `columns` is for the slim file the page will download. Measured over the
    real catalogue: `_id` is 25.15 MB of the full file's 38.9 MB, because
    upstream's sha256 per row is random hex and does not compress, while the
    three columns the pricer answers with come to 5.4 MB for all 739,719
    rows. The full file is the verification artifact — `_id` is what makes a
    difference against Mongo attributable to a row — and the slim one is what
    a visitor should have to fetch.

    The two are not asserted to agree by argument. `projects` compares them.
    """
    import pyarrow as pa
    import pyarrow.parquet as pq

    unknown = [name for name in columns if name not in COLUMNS]
    if unknown:
        raise BuildError(f"no such column(s): {', '.join(unknown)}; have {', '.join(COLUMNS)}")
    if KEY not in columns:
        raise BuildError(
            f"a catalogue without {KEY!r} cannot be looked up in: the pricer matches an "
            f"exact "
            f"string against that column and nothing else identifies a row to a caller."
        )
    ordered = sorted_rows(rows)
    where = {name: index for index, name in enumerate(COLUMNS)}
    table = pa.table(
        {
            name: pa.array(
                [row[where[name]] for row in ordered],
                type=pa.float64() if name == "ppg" else pa.int64() if name == "arrival" else pa.string(),
            )
            for name in columns
        }
    )
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    # No dictionary encoding on `smiles`: it is the lookup key and nearly
    # unique, so a dictionary would be as large as the column and cost a
    # second indirection to read.
    pq.write_table(
        table,
        out,
        row_group_size=row_group,
        compression="zstd",
        use_dictionary=[name for name in ("source", "lead_time", "file") if name in columns],
    )
    return out


def matching(
    path: Path | str, smiles: str, sources: list[str] | None = None
) -> list[dict[str, Any]]:
    """The rows the file holds for one molecule, in stored order.

    The query upstream's `find({"smiles": smiles, "source": {"$in": ...}})`
    becomes, pushed down to Parquet so that row-group statistics decide what
    is read: the file is sorted by `smiles`, so one group of `ROW_GROUP` rows
    is normally enough and the comparison exercises that pruning rather than
    a full scan.

    **Stored order is kept, and that is the whole point of returning a list.**
    `pricer.lowest` is `min`, which keeps the first of the equal minima, so
    the order decides a tie's `source`. Here the order is `arrival`; in Mongo
    it is the storage layout. The two agree on the price always and on the
    source except at a tie, which is why ties are excluded from the
    `catalogue` claim on both arms alike.

    This is **not** how the tab will read it. PLAN holds the buyables whole in
    memory, which makes the order an index's and not a file's; what that
    changes is latency, and the ordering rule above is the part that has to
    survive the change.
    """
    import pyarrow.parquet as pq

    predicate: list[tuple[str, str, Any]] = [("smiles", "==", smiles)]
    if sources is not None:
        predicate.append(("source", "in", sources))
    table = pq.read_table(path, filters=predicate)
    return table.to_pylist()


def rows_of(path: Path | str) -> Iterator[dict[str, Any]]:
    """The catalogue back out of the file, row by row, in stored order."""
    import pyarrow.parquet as pq

    for batch in pq.ParquetFile(path).iter_batches():
        yield from batch.to_pylist()


def build(files: Sequence[tuple[str, Path | str]], path: Path | str, *, row_group: int = ROW_GROUP):
    """Collapse the files and write the Parquet. Returns the path and census."""
    rows, census = collapse(files)
    return write(rows, path, row_group=row_group), census


# -- the file against the collection ------------------------------------------
#
# A whole-catalogue comparison rather than a corpus one, because here it is
# affordable: both sides are local, keyed by the same `_id`, and 739,719 rows
# of two short digests fit in a few hundred megabytes. A corpus would be the
# weaker claim for no saving, and it would leave the interesting case — a row
# the conversion dropped — to chance, since a sample of a corpus drawn *from
# the catalogue* cannot contain a row the conversion never wrote.


#: What the pricer answers with: the three fields `MongoPricer.lookup_smiles`
#: puts in its response and `is_terminal` reads. The claim is about these,
#: and they are also the slim file's columns — see `write`.
ANSWER = ("smiles", "ppg", "source")
#: Everything else the conversion carries. Compared separately, so that a
#: difference in a field nothing on the search path reads is reported as
#: itself rather than as a disagreement about a price.
CARRIED = ("lead_time", "properties")

#: How many differing rows to name in the report. Enough to read, few enough
#: that a wholesale difference does not produce a megabyte of JSON.
EXAMPLES = 20


def fingerprint(row: dict[str, Any], fields: tuple[str, ...]) -> str:
    """A short digest of some of a row's fields, comparable across the two sides.

    `ppg` goes in as `repr(float(...))`, which round-trips a double exactly,
    so two bit-identical doubles give the same digest and two that differ in
    the last place do not. Mongo may hold an integer where the file held one
    (`Census.integral` counts those; it reads zero), and `float()` makes the
    comparison about the value rather than about BSON's type tag — which is
    the right claim, since `PricerResponse` coerces to float before anything
    reads it.
    """
    import hashlib

    parts = []
    for field in fields:
        value = row.get(field)
        if field == "ppg":
            parts.append(repr(float(value)) if isinstance(value, (int, float)) else repr(value))
        elif field == "properties" and not isinstance(value, str):
            parts.append(json.dumps(value, separators=(",", ":")))
        else:
            parts.append(_text(value))
    return hashlib.blake2b(
        json.dumps(parts, separators=(",", ":")).encode(), digest_size=8
    ).hexdigest()


@dataclasses.dataclass(frozen=True)
class Difference:
    """What a row-for-row comparison of the file against the collection found."""

    collection_rows: int
    file_rows: int
    #: Rows present on both sides, so rows a digest could be compared for.
    compared: int
    #: In the collection and not in the file: a row the conversion dropped.
    #: The failure that matters most, because a dropped row is a molecule the
    #: port calls unpurchasable and the search then walks past.
    only_in_collection: int
    #: In the file and not in the collection: a row the conversion invented,
    #: which would make the port stop where upstream keeps going.
    only_in_file: int
    #: Rows on both sides whose answer fields differ.
    answers_differ: int
    #: Rows on both sides whose carried fields differ. Not part of the claim.
    carried_differs: int
    examples: list[dict[str, str]]

    @property
    def agrees(self) -> bool:
        return not (self.only_in_collection or self.only_in_file or self.answers_differ)

    def as_json(self) -> dict[str, Any]:
        return dataclasses.asdict(self) | {"agrees": self.agrees}


def digests(rows: Iterator[dict[str, Any]]) -> dict[str, tuple[str, str]]:
    """`_id` to (answer digest, carried digest) for every row of one side."""
    out: dict[str, tuple[str, str]] = {}
    for row in rows:
        key = row.get("_id")
        if not isinstance(key, str):
            raise BuildError(
                f"a row has no string `_id` ({key!r}), so it cannot be matched against the "
                f"other side. `Census.unkeyed` refuses this at build time; a collection that "
                f"holds one was loaded some other way."
            )
        out[key] = (fingerprint(row, ANSWER), fingerprint(row, CARRIED))
    return out


@dataclasses.dataclass(frozen=True)
class Projection:
    """The slim file against the full one, row for row in stored order."""

    full_rows: int
    slim_rows: int
    #: Rows whose answer fields differ, or that have no counterpart.
    differ: int
    columns: list[str]
    examples: list[dict[str, str]]

    @property
    def agrees(self) -> bool:
        return self.full_rows == self.slim_rows and self.differ == 0

    def as_json(self) -> dict[str, Any]:
        return dataclasses.asdict(self) | {"agrees": self.agrees}


def projects(full: Path | str, slim: Path | str, *, examples: int = EXAMPLES) -> Projection:
    """Is the slim file the full one with columns dropped, and nothing else?

    The page should download `ANSWER` and no more: `_id` is two thirds of the
    full file and nothing but this comparison reads it. But "dropping columns
    cannot change a row" is an argument, and the reason this repository keeps
    finding faults in its own instruments is that arguments of that shape are
    where they hide — a different sort, a different dictionary encoding, a
    `write` called with the rows in another order, and the slim file answers
    a different question at 5.4 MB.

    So it is compared instead, and **by position rather than by key**, which
    is the stronger claim: the two files agree row for row in stored order,
    so `pricer.lowest`'s tie-breaking by arrival resolves the same way in
    both. Comparing by `smiles` would pass a slim file whose rows within a
    molecule had been reordered, and that is exactly the difference that
    changes which vendor a tied molecule is bought from.
    """
    import pyarrow.parquet as pq

    slim_schema = pq.ParquetFile(slim).schema_arrow.names
    shared = [name for name in ANSWER if name in slim_schema]
    if not shared:
        raise BuildError(
            f"the slim file has none of {', '.join(ANSWER)}, so there is nothing to compare: "
            f"it holds {', '.join(slim_schema) or 'no columns'}."
        )
    full_rows = pq.read_table(full, columns=shared)
    slim_rows = pq.read_table(slim, columns=shared)
    differ = 0
    shown: list[dict[str, str]] = []
    left = full_rows.to_pylist()
    right = slim_rows.to_pylist()
    if not left or not right:
        raise BuildError(
            f"the full file offered {len(left)} rows and the slim one {len(right)}: with either "
            f"empty there is nothing to disagree about, and an empty comparison confirms "
            f"whatever it is asked."
        )
    for position in range(min(len(left), len(right))):
        if left[position] != right[position]:
            differ += 1
            if len(shown) < examples:
                shown.append(
                    {
                        "row": str(position),
                        "full": json.dumps(left[position], sort_keys=True),
                        "slim": json.dumps(right[position], sort_keys=True),
                    }
                )
    differ += abs(len(left) - len(right))
    return Projection(
        full_rows=len(left),
        slim_rows=len(right),
        differ=differ,
        columns=shared,
        examples=shown,
    )


def differences(
    collection: dict[str, tuple[str, str]],
    file: dict[str, tuple[str, str]],
    *,
    examples: int = EXAMPLES,
) -> Difference:
    """Compare the two sides by `_id`.

    Refuses an empty side rather than reporting that nothing disagreed. An
    agreement computed over no rows is the failure this repository keeps
    finding in its own instruments (`compare._same`, `judge_pricer`), and
    here it has a specific cause worth naming: a Parquet file the build
    wrote to the wrong path, or a collection the seed stage dropped and did
    not reload, both read as "zero rows, no differences".
    """
    if not collection or not file:
        raise BuildError(
            f"the collection offered {len(collection)} rows and the file {len(file)}: with "
            f"either side empty there is nothing to disagree about, and an empty comparison "
            f"confirms whatever it is asked. Check that the seed loaded and that the build "
            f"wrote where this is reading."
        )

    only_collection = collection.keys() - file.keys()
    only_file = file.keys() - collection.keys()
    both = collection.keys() & file.keys()

    answers = carried = 0
    shown: list[dict[str, str]] = []
    for key in sorted(both):
        mine, theirs = collection[key], file[key]
        if mine[0] != theirs[0]:
            answers += 1
            if len(shown) < examples:
                shown.append(
                    {"_id": key, "what": "answer", "collection": mine[0], "file": theirs[0]}
                )
        if mine[1] != theirs[1]:
            carried += 1
    for key in sorted(only_collection)[: max(examples - len(shown), 0)]:
        shown.append({"_id": key, "what": "only in the collection", "collection": "", "file": ""})
    for key in sorted(only_file)[: max(examples - len(shown), 0)]:
        shown.append({"_id": key, "what": "only in the file", "collection": "", "file": ""})

    return Difference(
        collection_rows=len(collection),
        file_rows=len(file),
        compared=len(both),
        only_in_collection=len(only_collection),
        only_in_file=len(only_file),
        answers_differ=answers,
        carried_differs=carried,
        examples=shown,
    )
