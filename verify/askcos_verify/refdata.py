"""Upstream's reference data, as one blob both arms can start from.

The stack seeds Mongo by fetching upstream's data and letting each module
import what it needs. That is fine once, and a poor foundation for a
comparison: the fetch needs egress, it is not pinned, and two fermenters that
did it at different times cannot be shown to have started from the same data.
So the data is exported once, kept on the shelf as a content-addressed blob,
and from then on it is a `Ref` — the same bytes on every machine that has it
(`ferment.blobs`).

Two things live here, both away from Mongo itself so they can be tested
without one:

- `inventory`: what Mongo holds, as collection names and document counts. It
  is read before the export because it is cheap and because it is what the
  export is keyed on — a claim under that key says "this data exported to this
  blob", so a second run of the chore finds the ref instead of dumping again
  (`ferment.lab.store.claimed`).
- `dump`: the collections as newline-delimited extended JSON in a tar, one
  entry per collection. Extended JSON rather than BSON because the point is a
  reference *input*, readable by whatever reads it next — phase 3 turns this
  into Parquet, and `bson.json_util` keeps the types that a plain `json.dumps`
  would quietly change.

The client is passed in rather than built here, so the tests use a stand-in
and nothing in this module needs a running Mongo.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import tarfile
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Protocol

# Databases that record where and when this ran, not what askcos knows.
# Exporting them would make the blob depend on its own history:
#
# - admin, config, local: Mongo's own bookkeeping.
# - logs: the gateway's call log. It held 14 rows on the first export, every
#   one of them a request the comparison itself had made, so a second export
#   after another run would key differently and claim to be different
#   reference data. Reference data cannot include a record of who read it.
# - cache: the gateway's own memo of module answers (`utils/cache.py`). It is
#   keyed by request and filled by whatever has been asked lately, so an
#   export after a tree search would carry that search's expansions. The
#   gateway drops this database when it starts, which says plainly enough that
#   nothing in it is data anyone is meant to keep.
# - results: saved tree-search results (`utils/tree_search_results.py`), one
#   document per search somebody ran. The output of using askcos, not an input
#   to it.
#
# Everything upstream ships as reference data lives in `askcos`.
SKIP_DATABASES = frozenset({"admin", "cache", "config", "local", "logs", "results"})


class Collection(Protocol):
    def count_documents(self, filter: dict[str, Any], /) -> int: ...
    def find(self, filter: dict[str, Any] | None = None, /) -> Iterator[dict[str, Any]]: ...


class Database(Protocol):
    def list_collection_names(self) -> list[str]: ...
    def __getitem__(self, name: str) -> Collection: ...


class Client(Protocol):
    def list_database_names(self) -> list[str]: ...
    def __getitem__(self, name: str) -> Database: ...


@dataclasses.dataclass(frozen=True)
class Inventory:
    """What Mongo holds: `db.collection` -> document count, in name order."""

    counts: dict[str, int]

    @property
    def documents(self) -> int:
        return sum(self.counts.values())

    def key(self) -> str:
        """The claim key for data that looks like this.

        Names and counts, not content: reading every document to hash it would
        cost as much as the export it is meant to let us skip. So the key says
        "a Mongo holding exactly these collections at exactly these counts",
        which is as much as a cheap reading can honestly claim — and the blob
        it names is content-addressed, so what is *fetched* is never in doubt.
        """
        canonical = json.dumps(dict(sorted(self.counts.items())), separators=(",", ":"))
        return f"refdata-{hashlib.sha256(canonical.encode()).hexdigest()[:16]}"

    def as_json(self) -> dict[str, Any]:
        return {"collections": dict(sorted(self.counts.items())), "documents": self.documents}


def inventory(client: Client) -> Inventory:
    """Read what Mongo holds now."""
    counts = {}
    for database in sorted(client.list_database_names()):
        if database in SKIP_DATABASES:
            continue
        for name in sorted(client[database].list_collection_names()):
            counts[f"{database}.{name}"] = client[database][name].count_documents({})
    return Inventory(counts=counts)


def dump(client: Client, found: Inventory, out: Path, encode: Any = None) -> Path:
    """Write the collections as a tar of newline-delimited JSON, one per entry.

    `encode` is the document-to-text function, `bson.json_util.dumps` when
    nothing else is given, so a caller without bson (the tests) can pass one.
    A gzip-compressed tar: the data is mostly template SMARTS, which compresses
    to a fraction of itself, and the blob is what travels between machines.
    """
    if encode is None:  # pragma: no cover - needs pymongo, which the tests don't have
        from bson import json_util

        encode = json_util.dumps
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, tarfile.open(out, "w:gz") as archive:
        for full in found.counts:
            database, _, name = full.partition(".")
            path = Path(tmp) / f"{full}.jsonl"
            with path.open("w") as handle:
                for document in client[database][name].find({}):
                    handle.write(f"{encode(document)}\n")
            archive.add(path, arcname=f"{full}.jsonl")
        manifest = Path(tmp) / "inventory.json"
        # The inventory travels inside the blob as well: whoever restores it
        # can check what they got against what was exported without a claim.
        manifest.write_text(json.dumps(found.as_json(), indent=1) + "\n")
        archive.add(manifest, arcname="inventory.json")
    return out


def restored_counts(archive: Path) -> dict[str, int]:
    """The counts recorded inside a blob, by reading only its manifest.

    What a `seeded` stage checks after loading one: that the data it put in is
    the data the export took out."""
    with tarfile.open(archive, "r:gz") as tar:
        member = tar.extractfile("inventory.json")
        if member is None:
            raise ValueError(f"{archive} has no inventory.json: it is not a refdata blob")
        return dict(json.loads(member.read())["collections"])
