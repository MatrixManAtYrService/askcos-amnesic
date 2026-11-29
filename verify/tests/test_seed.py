"""Loading a seed file: the streaming read, and who drops the collection.

No Mongo and no pymongo: `seed.load` takes the client and the upsert
operation as arguments. What is worth testing here is the two things that
would go wrong silently — a decoder that cannot handle a document split
across reads, and a drop that happens once per file instead of once per
collection, which would leave `buyables` holding only the last of four
catalogs.
"""

from __future__ import annotations

import gzip
import json

import pytest

from askcos_verify import datasets, seed


def write(tmp_path, documents, *, name="seed.json.gz", indent=None):
    path = tmp_path / name
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(documents, f, indent=indent)
    return path


class FakeCollection:
    def __init__(self):
        self.documents, self.operations, self.drops = [], [], 0

    def insert_many(self, documents):
        self.documents.extend(documents)

    def bulk_write(self, operations):
        self.operations.extend(operations)

    def drop(self):
        self.drops += 1
        self.documents, self.operations = [], []

    def count_documents(self, _filter):
        return len(self.documents)


class FakeMongo:
    def __init__(self):
        self.collections: dict[tuple[str, str], FakeCollection] = {}
        self.dropped_databases: list[str] = []

    def __getitem__(self, database):
        return _Database(self, database)

    def list_database_names(self):
        return sorted({database for database, _ in self.collections})

    def drop_database(self, name):
        self.dropped_databases.append(name)
        for key in [k for k in self.collections if k[0] == name]:
            del self.collections[key]


class _Database:
    def __init__(self, mongo, name):
        self.mongo, self.name = mongo, name

    def __getitem__(self, collection):
        return self.mongo.collections.setdefault((self.name, collection), FakeCollection())


def replace_one(filter_, document, upsert=False):
    return ("replace", filter_, document, upsert)


def insert_one(document):
    return ("insert", document)


def test_the_documents_of_an_array_come_out_one_at_a_time(tmp_path) -> None:
    path = write(tmp_path, [{"_id": i, "smiles": "CCO"} for i in range(5)])
    assert [d["_id"] for d in seed.documents(path)] == [0, 1, 2, 3, 4]


def test_a_document_split_across_reads_is_still_read(tmp_path, monkeypatch) -> None:
    # The real files are gigabytes uncompressed, so every document after the
    # first chunk arrives in pieces. A tiny chunk size reproduces that here.
    monkeypatch.setattr(seed, "CHUNK", 8)
    big = [{"_id": i, "payload": "x" * 50} for i in range(6)]
    path = write(tmp_path, big)
    assert [d["_id"] for d in seed.documents(path)] == list(range(6))
    assert all(len(d["payload"]) == 50 for d in seed.documents(path))


def test_pretty_printed_files_read_the_same(tmp_path) -> None:
    # Nothing promises upstream's files are compact.
    path = write(tmp_path, [{"_id": 1}, {"_id": 2}], indent=2)
    assert [d["_id"] for d in seed.documents(path)] == [1, 2]


def test_an_empty_array_loads_nothing_rather_than_failing(tmp_path) -> None:
    assert list(seed.documents(write(tmp_path, []))) == []


def test_something_that_is_not_an_array_is_an_error(tmp_path) -> None:
    path = tmp_path / "wrong.json.gz"
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump({"_id": 1}, f)  # one object, not an array of them
    with pytest.raises(seed.SeedError, match="expected a JSON array"):
        list(seed.documents(path))


def test_an_array_of_scalars_is_an_error(tmp_path) -> None:
    with pytest.raises(seed.SeedError, match="expected objects"):
        list(seed.documents(write(tmp_path, [1, 2, 3])))


def test_a_truncated_document_is_an_error_not_a_short_load(tmp_path) -> None:
    # A download that stopped mid-document must not look like a small file.
    path = tmp_path / "cut.json.gz"
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write('[{"_id": 1}, {"_id": 2, "smi')
    with pytest.raises(seed.SeedError, match="unfinished document"):
        list(seed.documents(path))


def test_inserting_puts_every_document_in_the_collection(tmp_path) -> None:
    client = FakeMongo()
    path = write(tmp_path, [{"_id": i} for i in range(10)])
    loaded = seed.load(client, path, database="askcos", collection="chemicals", batch=3)
    assert loaded.documents == 10 and not loaded.dropped
    assert len(client.collections[("askcos", "chemicals")].documents) == 10


def test_dropping_is_asked_for_separately_from_inserting(tmp_path) -> None:
    client = FakeMongo()
    path = write(tmp_path, [{"_id": 1}])
    seed.load(client, path, database="askcos", collection="chemicals")
    seed.load(client, path, database="askcos", collection="chemicals", drop=True)
    assert client.collections[("askcos", "chemicals")].drops == 1


def test_upserting_matches_on_id_as_mongoimport_does(tmp_path) -> None:
    client = FakeMongo()
    path = write(tmp_path, [{"_id": "abc", "ppg": 1.0}])
    loaded = seed.load(
        client, path, database="askcos", collection="buyables",
        mode="upsert", replace_one=replace_one, insert_one=insert_one,
    )  # fmt: skip
    op = client.collections[("askcos", "buyables")].operations[0]
    assert loaded.mode == "upsert"
    assert op == ("replace", {"_id": "abc"}, {"_id": "abc", "ppg": 1.0}, True)


def test_a_document_with_no_id_is_inserted_as_mongoimport_would(tmp_path) -> None:
    # What mongoimport does with nothing to match on. No file in the bkms
    # profile needs this — the upserted ones all carry an _id — but refusing
    # such a document would be a difference from upstream dressed up as
    # strictness, and `unkeyed` is what would make it visible.
    client = FakeMongo()
    path = write(tmp_path, [{"smiles": "CCO"}, {"_id": "k", "smiles": "CCC"}])
    loaded = seed.load(
        client, path, database="askcos", collection="reactions",
        mode="upsert", replace_one=replace_one, insert_one=insert_one,
    )  # fmt: skip
    assert loaded.documents == 2 and loaded.unkeyed == 1
    kinds = [op[0] for op in client.collections[("askcos", "reactions")].operations]
    assert kinds == ["insert", "replace"]


def test_an_unknown_mode_is_refused(tmp_path) -> None:
    with pytest.raises(seed.SeedError, match="insert or upsert"):
        seed.load(FakeMongo(), write(tmp_path, []), database="askcos", collection="x", mode="merge")


def test_the_first_file_of_a_collection_drops_it_and_the_rest_do_not() -> None:
    # This is how upstream loads the four buyables catalogs, and the reason a
    # seed run can be repeated: load the same list twice, get the same
    # collection.
    buyables = list(datasets.PROFILES["bkms"])
    steps = seed.plan(buyables, datasets.BY_NAME)
    drops = [(name, first) for name, first in steps if first]
    assert len(drops) == len({datasets.BY_NAME[n].collection for n in buyables})
    first_buyable = next(n for n, _ in steps if n.startswith("buyables/"))
    assert dict(steps)[first_buyable] is True
    assert all(
        not first for name, first in steps
        if name.startswith("buyables/") and name != first_buyable
    )  # fmt: skip


def test_the_plan_keeps_the_order_it_was_given() -> None:
    # The buyables upsert into each other, so the order decides which vendor's
    # price survives for a compound two catalogs both list.
    names = list(datasets.PROFILES["bkms"])
    assert [name for name, _ in seed.plan(names, datasets.BY_NAME)] == names


def test_wiping_clears_collections_the_profile_does_not_load() -> None:
    """The fault run 25 hid: a profile that names no catalogues, on a volume
    that already held 739,719 of them, produced a search that stopped on
    prices under a key claiming three files. What a stage establishes has to
    include what is absent."""
    client = FakeMongo()
    # Something a previous, larger profile left behind.
    client["askcos"]["buyables"].insert_many([{"_id": "old", "ppg": 1.0}])
    assert client.collections[("askcos", "buyables")].documents

    dropped = seed.wipe(client, datasets.BY_NAME)
    assert "askcos.buyables" in dropped
    assert not client.collections[("askcos", "buyables")].documents
    # Every collection the manifest knows, each dropped once however many
    # files feed it: the four buyables catalogs share one.
    assert len(set(dropped)) == len(dropped)
    expected = {f"{d.database}.{d.collection}" for d in datasets.MANIFEST}
    assert set(dropped) == expected


def test_wiping_then_loading_leaves_only_what_was_loaded() -> None:
    client = FakeMongo()
    client["askcos"]["buyables"].insert_many([{"_id": "old"}])
    seed.wipe(client, datasets.BY_NAME)
    assert client.collections[("askcos", "buyables")].count_documents({}) == 0


def test_wiping_drops_whole_databases_when_the_server_can_be_asked() -> None:
    """The stronger version, and why it is the one the stage uses.

    A manifest-driven wipe only clears collections this code knows the names
    of. One seeded by another route, or by a profile edited since, survives it
    — invisible, and therefore exactly the kind of leftover that made run 25
    confirm a search against data nobody asked for. Asking Mongo what it holds
    removes that blind spot.
    """
    client = FakeMongo()
    client["askcos"]["buyables"].insert_many([{"_id": "old"}])
    client["somethingelse"]["leftovers"].insert_many([{"_id": "x"}])
    for keep in ("admin", "config", "local"):
        client[keep]["system"].insert_many([{"_id": "mongo's own"}])

    dropped = seed.wipe(client, datasets.BY_NAME, databases=client.list_database_names())

    assert set(dropped) == {"askcos", "somethingelse"}
    assert not client.collections.get(("askcos", "buyables"))
    assert not client.collections.get(("somethingelse", "leftovers"))
    # Dropping Mongo's own databases would break the server.
    assert all(client.collections.get((keep, "system")) for keep in ("admin", "config", "local"))
