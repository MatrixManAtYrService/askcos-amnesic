"""Loading upstream's seed files into Mongo, the way upstream loads them.

Upstream does this with `mongoimport --type json --jsonArray`, from
`deploy.sh`. This fermenter has no `mongoimport`: adding mongodb-tools to the
VM's closure for a job pymongo can do would be a worse trade, since pymongo
is already there for `refdata`. So this is that import, with the parts that
decide what the resulting database *is* kept faithfully:

- **`--jsonArray` means one JSON array per file**, not one object per line.
  The largest file is 405 MB gzipped, which is gigabytes of documents, so it
  is read with a streaming decoder rather than `json.load` — a loader that
  needs the whole array in memory would work on every file in the manifest
  except the one that matters.
- **insert versus upsert, and who drops the collection.** `deploy.sh` drops
  `buyables` while loading the first of four files and upserts the other
  three into it (`DB_DROP=""`). Loading them in another order, or inserting
  where it upserts, gives a different collection — so the mode is carried per
  dataset in `datasets.MANIFEST` and `drop` is the caller's decision, made
  once per collection rather than once per file.
- **upsert is by `_id`**, which is what `mongoimport --mode upsert` does
  without `--upsertFields`. Upstream's buyables use a sha256 of the SMILES
  and the vendor as `_id`, so the same compound from two catalogs collides on
  purpose, and the last writer wins. That is the behaviour being reproduced,
  not a bug being tolerated.
- **a document with no `_id` is inserted, not refused**, because that is what
  `mongoimport` does when it has nothing to match on. Measured on the real
  files, nothing in the `bkms` profile needs it: every document of the three
  upserted files carries an `_id`, and the one file that has none
  (`historian.bkms_metabolic.json.gz`) is inserted, where an id is
  irrelevant. `Loaded.unkeyed` counts them anyway — it read 0 on the first
  real load — so a future file that does need it says so instead of quietly
  growing a collection on every run. What keeps a *run* repeatable is
  dropping the collection before its first file (`plan`), not the mode.

Nothing here knows about a fermenter: the client is passed in, so the whole
thing is exercised against a stand-in (`tests/test_seed.py`).
"""

from __future__ import annotations

import dataclasses
import gzip
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Protocol

# How many documents go to Mongo at once. Large enough that the round trip is
# not the cost, small enough that a batch is not megabytes of BSON.
BATCH = 2_000

# How much of the file is decoded at a time while looking for the next
# document. Bigger than any single document in these files, so the decoder
# always has a whole one to find.
CHUNK = 1 << 20


class Collection(Protocol):
    def insert_many(self, documents: list[dict[str, Any]], /) -> Any: ...
    def bulk_write(self, operations: list[Any], /) -> Any: ...
    def drop(self) -> Any: ...
    def count_documents(self, filter: dict[str, Any], /) -> int: ...


class Database(Protocol):
    def __getitem__(self, name: str) -> Collection: ...


class Client(Protocol):
    def __getitem__(self, name: str) -> Database: ...
    def list_database_names(self) -> list[str]: ...
    def drop_database(self, name: str, /) -> Any: ...


class SeedError(RuntimeError):
    pass


@dataclasses.dataclass(frozen=True)
class Loaded:
    """What one file put where."""

    name: str
    database: str
    collection: str
    documents: int
    mode: str
    dropped: bool
    # Documents an upsert had no key for, so they were inserted: see the
    # module docstring. Zero for an insert load, where every document is.
    unkeyed: int = 0

    def as_json(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def documents(path: Path | str) -> Iterator[dict[str, Any]]:
    """The documents of a gzipped JSON array, one at a time.

    Written out rather than taken from a library because the shape is narrow
    (an array of objects) and the alternative is a dependency in the VM's
    closure for twenty files. `JSONDecoder.raw_decode` does the work: it
    returns one value and where it stopped, so the buffer is advanced past
    each document and refilled when it runs short.
    """
    decoder = json.JSONDecoder()
    with gzip.open(path, "rt", encoding="utf-8") as f:
        buffer = ""
        started = False
        while True:
            if not started:
                # Everything before the array's first bracket, which upstream's
                # files do not have, but a file that lost its head would.
                buffer = buffer.lstrip()
                while not buffer:
                    block = f.read(CHUNK)
                    if not block:
                        return
                    buffer = block.lstrip()
                if buffer[0] != "[":
                    raise SeedError(f"{path}: expected a JSON array, found {buffer[:40]!r}")
                buffer, started = buffer[1:], True
            buffer = buffer.lstrip().lstrip(",").lstrip()
            if buffer.startswith("]"):
                return
            if not buffer:
                block = f.read(CHUNK)
                if not block:
                    return  # an array that ends without its bracket: take what we read
                buffer = block
                continue
            try:
                document, end = decoder.raw_decode(buffer)
            except json.JSONDecodeError:
                block = f.read(CHUNK)
                if not block:
                    raise SeedError(f"{path}: unfinished document at the end of the file") from None
                buffer += block
                continue
            if not isinstance(document, dict):
                raise SeedError(f"{path}: expected objects in the array, found {type(document).__name__}")
            yield document
            buffer = buffer[end:]


def load(
    client: Client,
    path: Path | str,
    *,
    database: str,
    collection: str,
    mode: str = "insert",
    drop: bool = False,
    batch: int = BATCH,
    replace_one: Any = None,
    insert_one: Any = None,
) -> Loaded:
    """Load one seed file into one collection.

    `drop` is separate from `mode` because upstream drops a collection on the
    first of several files and not on the rest; a loader that dropped whenever
    it inserted would leave `buyables` holding only the last catalog.

    `replace_one` and `insert_one` are pymongo's `ReplaceOne` and `InsertOne`,
    passed in so that the upsert path is testable without pymongo installed.
    """
    if mode not in ("insert", "upsert"):
        raise SeedError(f"unknown mode {mode!r}: insert or upsert")
    target = client[database][collection]
    if drop:
        target.drop()
    if mode == "upsert" and (replace_one is None or insert_one is None):
        from pymongo import InsertOne, ReplaceOne  # imported here: tests pass their own

        replace_one = replace_one or ReplaceOne
        insert_one = insert_one or InsertOne
    count = unkeyed = 0
    pending: list[Any] = []
    for document in documents(path):
        if mode == "insert":
            pending.append(document)
        else:
            key = document.get("_id")
            if key is None:
                # Nothing to match on, so mongoimport inserts and Mongo makes
                # an id. Faithful, and counted.
                pending.append(insert_one(document))
                unkeyed += 1
            else:
                pending.append(replace_one({"_id": key}, document, upsert=True))
        if len(pending) >= batch:
            _flush(target, pending, mode)
            count += len(pending)
            pending = []
    if pending:
        _flush(target, pending, mode)
        count += len(pending)
    return Loaded(
        name=str(path).split("/")[-1],
        database=database,
        collection=collection,
        documents=count,
        mode=mode,
        dropped=drop,
        unkeyed=unkeyed,
    )


def _flush(target: Collection, pending: list[Any], mode: str) -> None:
    if mode == "insert":
        target.insert_many(pending)
    else:
        target.bulk_write(pending)


# Mongo's own databases, and the two the gateway writes while it runs: its
# memo of module answers and its saved searches. Dropping `admin`, `config` or
# `local` would break the server; dropping the gateway's two is harmless (it
# drops `cache` at start anyway) but they are not reference data, so they are
# not this stage's business either. Same taxonomy as `refdata.SKIP_DATABASES`,
# for the same reason.
KEEP_DATABASES = frozenset({"admin", "config", "local"})


def wipe(client: Client, manifest: dict[str, Any], databases: list[str] | None = None) -> list[str]:
    """Drop everything that is not Mongo's own, so the load decides the state.

    `databases` is what the server reports it holds, when the caller can ask;
    without it this falls back to the collections the manifest names, which is
    all that can be known offline. Asking the server is the stronger version
    and the one the stage uses: a collection seeded by some other route, or by
    a profile that has since been edited, is invisible to the manifest and
    would survive a manifest-driven wipe — which is the fault this function
    exists for, one layer down.

    Because `seeded` is supposed to *establish* a state, not add to one. It
    drops the collections it loads, which makes a reload repeatable but says
    nothing about collections it does not load — and the volume it starts from
    is whatever the stack's checkpoint held, which on this fermenter was a
    fully seeded Mongo. Run 25 asked for a profile with no catalogues and got
    a search that stopped on prices anyway: 739,719 buyables were still there,
    from a run two commits earlier, and the stage's key said the state was the
    three files it had loaded.

    That is the same fault as the `export_refdata` one (FERMENT.md): a name
    that claims a data state while the data comes from somewhere else. A key
    is only worth having if the same key means the same Mongo, so what is
    *absent* has to be part of what the stage establishes.
    """
    dropped = []
    if databases is not None:
        for database in sorted(databases):
            if database in KEEP_DATABASES:
                continue
            client.drop_database(database)
            dropped.append(database)
        return dropped
    for dataset in manifest.values():
        target = client[dataset.database][dataset.collection]
        name = f"{dataset.database}.{dataset.collection}"
        if name not in dropped:
            target.drop()
            dropped.append(name)
    return dropped


def plan(names: list[str], manifest: dict[str, Any]) -> list[tuple[str, bool]]:
    """Which files to load, and which of them drops its collection first.

    The first file named for a collection drops it; the rest add to it. That
    makes a seed run idempotent — load the same list twice and the collection
    holds the same thing — which a per-file `drop` flag would not.
    """
    seen: set[str] = set()
    out = []
    for name in names:
        dataset = manifest[name]
        first = dataset.collection not in seen
        seen.add(dataset.collection)
        out.append((name, first))
    return out
