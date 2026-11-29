"""Load the seed data this fermenter was given into Mongo, and say what it holds.

The chore that makes increment 4 worth anything: until Mongo holds upstream's
reference data, `export_refdata` exports the gateway's configuration and
nothing else, and a tree search has to be told what to stop at because
nothing is purchasable.

The data arrives by `askcos-verify data push`, from the drive attached to the
laptop — **not** fetched here. That is the point of the split: the download
happened once, to a disk that outlives every fermenter, and a blank fermenter
costs a copy. A stage that fetched would make every new fermenter pay again,
and would need the attach held while it ran.

The load is checkpointed and keyed on the files it loaded, by name and
digest, so:

- a second run with the same data restores instead of loading again;
- a run with *different* data is a different stage, rather than quietly
  adding to a collection somebody else's run filled.

What it does not do is claim anything. It is a chore, like `export_refdata`:
the counts it reports are evidence for the flows that come after, and the
comparison that uses them is `templ_rel_matches` and `tree_search_matches`.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from pathlib import Path

from ferment.flow import FlowExperiment, experiment, note, stage
from pydantic import BaseModel

from askcos_verify import datasets, seed, stack
from askcos_verify.stages import REPO, Broken, Deployed, arch, upstream_up, wait_until_up

MONGO_URL = "mongodb://127.0.0.1:27017"


@dataclasses.dataclass
class Params:
    """What the run was submitted with (`--param name=value`)."""

    profile: str = "bkms"
    mongo_url: str = MONGO_URL
    modules: str = "mongo"
    # Delete each file once its documents are in Mongo. The loaded form is
    # what the stack reads, the drive holds the source, and the volume is the
    # one copy worth not keeping twice.
    forget_files: bool = True
    batch: int = seed.BATCH


class Seeded(BaseModel):
    """What went into Mongo, and from what."""

    profile: str
    files: list[dict]
    documents: int
    collections: dict[str, int]
    key: str


def _data_root() -> Path:
    """Where `data push` put the files, on the volume."""
    import os

    state = Path(os.environ.get("ASKCOS_AMNESIC_STATE", Path.home() / "ferment" / "askcos"))
    return state / "data" / "db"


def _digest(path: Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(chunk):
            digest.update(block)
    return digest.hexdigest()


def _present(names: list[str]) -> list[tuple[str, str]]:
    """The named files that are here, with their digests, in the order given.

    Order is kept because the buyables upsert into one another: which vendor's
    price survives for a compound two catalogs both list is decided by it.
    """
    root = _data_root()
    found = []
    for name in names:
        path = root / name
        if not path.exists():
            raise Broken(
                f"{name} is not on this fermenter. Send it from the drive first:\n"
                f"  nix run ./verify# -- data push <fermenter> --profile <profile>"
            )
        found.append((name, _digest(path)))
    return found


@stage("seeded-{key}", checkpoint=True, uses_stack=False, reads=True)
def seeded(start: Deployed, key: str, profile: str, files: tuple[tuple[str, str], ...], p: Params) -> Seeded:
    """Load each file into its collection, dropping the collection first.

    `start` is the deployment handoff, unread: what it does is restore the
    stack this stage needs. `key` and `files` are arguments so the digests are
    in the fingerprint — the same profile loaded from different bytes is not
    the same stage.

    The first file of each collection drops it (`seed.plan`), which is what
    makes the whole load repeatable: upstream's own load is not, because the
    reaction files have no `_id` for an upsert to match on.
    """
    from pymongo import MongoClient

    wait_until_up(start.modules)
    client: MongoClient = MongoClient(p.mongo_url, serverSelectionTimeoutMS=30_000)
    client.server_info()  # fail here, with a connection error, not mid-load

    root = _data_root()
    names = [name for name, _ in files]
    loaded, collections = [], {}
    for name, drops in seed.plan(names, datasets.BY_NAME):
        dataset = datasets.BY_NAME[name]
        note(loading=name, collection=dataset.collection, mode=dataset.mode, drop=drops)
        result = seed.load(
            client,
            root / name,
            database=dataset.database,
            collection=dataset.collection,
            mode=dataset.mode,
            drop=drops,
            batch=p.batch,
        )
        note(loaded=name, documents=result.documents, unkeyed=result.unkeyed)
        loaded.append(result.as_json())
        if p.forget_files:
            (root / name).unlink(missing_ok=True)

    for dataset in {datasets.BY_NAME[n].collection: datasets.BY_NAME[n] for n in names}.values():
        collections[f"{dataset.database}.{dataset.collection}"] = client[dataset.database][
            dataset.collection
        ].count_documents({})
    note(collections=json.dumps(collections), forgot_files=p.forget_files)
    return Seeded(
        profile=profile,
        files=loaded,
        documents=sum(r["documents"] for r in loaded),
        collections=collections,
        key=key,
    )


@experiment()
def seed_mongo(x: FlowExperiment, p: Params) -> dict[str, object]:
    """Load the pushed seed data into Mongo and report what Mongo then holds."""
    commit = stack.pushed_commit(REPO)
    try:
        wanted = datasets.wanted(None, p.profile)
    except datasets.StashError as e:
        raise Broken(str(e)) from e
    names = [d.name for d in wanted]
    x.note(commit=commit, profile=p.profile, files=len(names), arch=arch())

    found = _present(names)
    # The key is the files and their digests, so a restored checkpoint says
    # which data it holds rather than only which profile was asked for.
    canonical = json.dumps(found, separators=(",", ":"))
    key = hashlib.sha256(canonical.encode()).hexdigest()[:16]
    x.note(key=key, megabytes=round(sum(datasets.BY_NAME[n].bytes for n in names) / 1e6, 1))

    modules = tuple(m.strip() for m in p.modules.split(",") if m.strip())
    deployed = upstream_up(commit, modules)
    result = seeded(deployed, key, p.profile, tuple(found), p)

    x.note(documents=result.documents, collections=json.dumps(result.collections))
    return x.report(
        commit=commit,
        profile=p.profile,
        arch=arch(),
        seeded=result.model_dump(),
    )
