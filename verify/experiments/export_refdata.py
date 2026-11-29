"""Export upstream's reference data once, and keep it on the shelf.

A chore, not a comparison: no arms and nothing predicted. It stands upstream
up (the same stage `templ_rel_matches` uses, so it restores that checkpoint
rather than making it again), reads what Mongo holds, and puts it on the shelf
as one content-addressed blob.

Why it is worth a run of its own: the stack seeds Mongo by fetching upstream's
data, which needs egress, is not pinned, and leaves two fermenters unable to
show they started from the same thing. A blob is the opposite on all three
counts — `sha256:…` names the same bytes everywhere, `ferment.lab.store`
fetches it through whichever attach is up, and a run can *require* it without
saying where it lives. That blob is the `data: Ref` both arms start from, and
the input phase 3 turns into Parquet.

What it leaves behind:

- the blob, in this fermenter's store (the shelf's, when the cache is mounted,
  so it outlives the VM);
- a claim under `refdata-<digest of the collections and their counts>`, which
  is what makes a second run cheap: the claim is looked up *before* the dump,
  and a fermenter that already exported this data answers with the ref;
- a report naming the ref, the collections and the counts, so what the blob
  contains is readable without fetching it.

The restore side is deliberately not here. Loading a blob into Mongo is a
`seeded` stage of the flows that need it, and writing it before anything
consumes it would be guessing at its interface.
"""

from __future__ import annotations

import dataclasses

from ferment.blobs import Ref
from ferment.flow import FlowExperiment, experiment, note, stage
from ferment.lab import store as shelf
from pydantic import BaseModel

from askcos_verify import refdata
from askcos_verify.stages import Broken, Deployed, upstream_up, wait_until_up, work_path


@dataclasses.dataclass
class Params:
    """What the run was submitted with (`--param name=value`)."""

    # Mongo alone: the data is what this exports, and the six module
    # environments are not needed to read it. `upstream_up` is keyed on the
    # modules, so this is a different arm of that stage from the comparison's
    # — asking for all three would reuse the comparison's checkpoint instead.
    modules: str = "mongo"
    mongo_url: str = "mongodb://127.0.0.1:27017"
    # Export even when a claim says this data is already on a shelf somewhere.
    again: bool = False


class Refdata(BaseModel):
    """The blob, and what is in it."""

    ref: str
    bytes: int
    collections: dict[str, int]
    documents: int
    reused: bool  # A claim already named this blob: nothing was dumped.


@stage("refdata-{commit}", uses_stack=False, reads=True)
def refdata_exported(start: Deployed, commit: str, mongo_url: str, again: bool) -> Refdata:
    """Read Mongo, and put its contents on the shelf as one blob.

    Not checkpointed: a checkpoint would snapshot the volume to memoise a
    value that the shelf's own claim already memoises, and the claim travels
    between fermenters while a checkpoint does not. The stage is cheap to
    repeat and cheap to skip, which is the point of reading the inventory
    first.

    `start` is never read in the body, and is still the most important
    argument: taking a `Handoff` is how a stage says which workload state it
    begins from, so flow restores that checkpoint before this runs. The blob
    therefore corresponds to a state that can be returned to, rather than to
    whatever the fermenter happened to be doing.
    """
    import pymongo  # Imported here: only this stage needs it.

    # The handoff puts the data back; it does not promise Mongo is listening.
    # A checkpoint of the volume stops and restarts the stack, so a stage that
    # follows one has to wait for the port rather than assume it.
    wait_until_up(start.modules)
    client = pymongo.MongoClient(mongo_url, serverSelectionTimeoutMS=30_000)
    found = refdata.inventory(client)
    if not found.counts:
        raise Broken(
            f"{mongo_url} holds no collections to export: is the stack seeded? "
            "(`board` shows mongo up; a fresh volume has nothing in it yet)"
        )
    key = found.key()
    note(inventory=key, collections=len(found.counts), documents=found.documents)

    claimed = None if again else shelf.claimed(key)
    if claimed and claimed.get("ref"):
        ref = Ref.parse(claimed["ref"])
        where = shelf.need(ref, "the reference data")
        note(refdata="already exported", ref=str(ref), size=where.size(ref))
        return Refdata(ref=str(ref), bytes=where.size(ref), collections=found.counts,
                       documents=found.documents, reused=True)  # fmt: skip

    out = work_path("refdata", "mongo", commit, suffix=".tar.gz")
    note(exporting=str(out), collections=len(found.counts))
    refdata.dump(client, found, out)
    store = shelf.local()
    ref = store.put_file(out)
    # The claim is what another fermenter reads to skip this work. It holds the
    # ref and the inventory, so a reader can tell what it is being offered
    # without fetching the blob first.
    store.claim(key, {"ref": str(ref), **found.as_json(), "commit": commit})
    out.unlink(missing_ok=True)  # The blob is the copy that matters now.
    note(refdata="exported", ref=str(ref), size=store.size(ref))
    return Refdata(ref=str(ref), bytes=store.size(ref), collections=found.counts,
                   documents=found.documents, reused=False)  # fmt: skip


@experiment()
def export_refdata(x: FlowExperiment, p: Params) -> dict[str, object]:
    """Stand Mongo up, export what it holds, and report the blob."""
    from askcos_verify import stack  # Read the commit the client pushed.
    from askcos_verify.stages import REPO

    commit = stack.pushed_commit(REPO)
    x.note(commit=commit, mongo=p.mongo_url, modules=p.modules)
    deployed = upstream_up(commit, tuple(m.strip() for m in p.modules.split(",") if m.strip()))
    exported = refdata_exported(deployed, commit, p.mongo_url, p.again)
    x.note(
        ref=exported.ref,
        megabytes=round(exported.bytes / 1e6, 1),
        documents=exported.documents,
        reused=exported.reused,
    )
    return x.report(commit=commit, refdata=exported.model_dump())
