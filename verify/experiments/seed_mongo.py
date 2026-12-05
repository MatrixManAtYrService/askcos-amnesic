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

from ferment.flow import FlowExperiment, experiment

from askcos_verify import datasets, seed, stack
from askcos_verify.stages import REPO, Broken, arch, present, seed_key, seeded, upstream_up

MONGO_URL = "mongodb://127.0.0.1:27017"


@dataclasses.dataclass
class Params:
    """What the run was submitted with (`--param name=value`)."""

    profile: str = "bkms"
    mongo_url: str = MONGO_URL
    modules: str = "mongo"
    # Keep the pushed files after loading. They are what another flow hashes
    # to name this state (`seed_key`), so deleting them would save 47 MB and
    # cost the ability to start a tree search from the seeded Mongo.
    forget_files: bool = False
    batch: int = seed.BATCH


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

    found = present(names)
    key = seed_key(found)
    x.note(key=key, megabytes=round(sum(datasets.BY_NAME[n].bytes for n in names) / 1e6, 1))

    modules = tuple(m.strip() for m in p.modules.split(",") if m.strip())
    stack_key = stack.stack_key(REPO, list(modules))
    x.note(stack=stack_key)
    deployed = upstream_up(stack_key, modules)
    result = seeded(
        deployed, key, p.profile, tuple(found),
        mongo_url=p.mongo_url, forget_files=p.forget_files, batch=p.batch,
    )  # fmt: skip

    x.note(documents=result.documents, collections=result.collections)
    return x.report(commit=commit, profile=p.profile, arch=arch(), seeded=result.model_dump())
