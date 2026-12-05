"""What the reference-data export puts in the blob, and what it keys on.

No Mongo here: `askcos_verify.refdata` takes the client as an argument, so a
stand-in with three collections exercises the whole thing. What the tests are
really about is the claim key — the one place where being wrong would mean a
run reusing somebody else's data and calling it reproducible.
"""

from __future__ import annotations

import json
import tarfile

from askcos_verify import refdata


class FakeCollection:
    def __init__(self, documents):
        self.documents = documents

    def count_documents(self, _filter):
        return len(self.documents)

    def find(self, _filter=None):
        return iter(self.documents)


class FakeDatabase:
    def __init__(self, collections):
        self.collections = {k: FakeCollection(v) for k, v in collections.items()}

    def list_collection_names(self):
        return list(self.collections)

    def __getitem__(self, name):
        return self.collections[name]


class FakeMongo:
    def __init__(self, databases):
        self.databases = {k: FakeDatabase(v) for k, v in databases.items()}

    def list_database_names(self):
        return list(self.databases)

    def __getitem__(self, name):
        return self.databases[name]


def mongo(**extra):
    return FakeMongo(
        {
            "askcos": {
                "templates": [{"_id": "t1", "smarts": "[C:1]>>[C:1]Br"}, {"_id": "t2"}],
                "buyables": [{"_id": "b1", "smiles": "CCO"}],
            },
            # Bookkeeping that says where and when this ran rather than what
            # askcos holds. `logs` is the gateway's own call log, and it is the
            # one that matters: it grows every time an experiment runs, so
            # exporting it would make the same data key differently.
            "admin": {"system.version": [{"_id": "x"}]},
            "local": {"startup_log": [{"_id": "y"}]},
            "logs": {"api_calls": [{"_id": "call-1"}, {"_id": "call-2"}]},
            # Written by using askcos, not shipped with it: the gateway's memo
            # of module answers, and the trees somebody searched for.
            "cache": {"tree_search_expand_one": [{"_id": "memo-1"}]},
            "results": {"results": [{"_id": "search-1"}]},
            **extra,
        }
    )


def test_the_inventory_leaves_mongo_s_own_bookkeeping_out() -> None:
    found = refdata.inventory(mongo())
    assert found.counts == {"askcos.buyables": 1, "askcos.templates": 2}
    assert found.documents == 3


def test_reading_the_data_does_not_change_what_the_data_is() -> None:
    # The gateway logs every call, caches every module answer and saves every
    # tree somebody searched for. If any of those counted, every export would
    # claim to be new reference data.
    before = refdata.inventory(mongo())
    busier = FakeMongo(
        {
            **{
                k: {n: list(c.documents) for n, c in v.collections.items()}
                for k, v in mongo().databases.items()
            },
            "logs": {"api_calls": [{"_id": f"call-{i}"} for i in range(99)]},
            "cache": {"tree_search_expand_one": [{"_id": f"memo-{i}"} for i in range(40)]},
            "results": {"results": [{"_id": f"search-{i}"} for i in range(7)]},
        }
    )
    assert refdata.inventory(busier).key() == before.key()


def test_the_key_is_the_collections_and_their_counts() -> None:
    # Same data, read twice, must key the same or nothing is ever reused.
    assert refdata.inventory(mongo()).key() == refdata.inventory(mongo()).key()
    # One more document is different data, and must not reuse the old blob.
    more = mongo(extra={"notes": [{"_id": "n1"}]})
    assert refdata.inventory(more).key() != refdata.inventory(mongo()).key()


def test_the_key_fits_what_a_claim_will_accept() -> None:
    from ferment.blobs import KEY

    assert KEY.fullmatch(refdata.inventory(mongo()).key())


def test_the_blob_holds_one_file_per_collection_and_its_inventory(tmp_path) -> None:
    client = mongo()
    found = refdata.inventory(client)
    out = refdata.dump(client, found, tmp_path / "refdata.tar.gz", encode=json.dumps)
    with tarfile.open(out, "r:gz") as tar:
        assert sorted(tar.getnames()) == [
            "askcos.buyables.jsonl",
            "askcos.templates.jsonl",
            "inventory.json",
        ]
        templates = tar.extractfile("askcos.templates.jsonl")
        assert templates is not None
        lines = templates.read().decode().strip().splitlines()
    assert [json.loads(line)["_id"] for line in lines] == ["t1", "t2"]


def test_the_counts_can_be_read_back_without_the_documents(tmp_path) -> None:
    # What a `seeded` stage checks after loading a blob: that what went in is
    # what the export took out. Reading the manifest alone keeps that cheap.
    client = mongo()
    found = refdata.inventory(client)
    out = refdata.dump(client, found, tmp_path / "refdata.tar.gz", encode=json.dumps)
    assert refdata.restored_counts(out) == found.counts
