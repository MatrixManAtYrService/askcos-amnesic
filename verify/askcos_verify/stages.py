"""The stages the experiments share, and the few things they all need.

Stages are found by name: `@stage("upstream-up-{commit}")` is the same stage
whichever script calls it, and a checkpoint one script made is one another
restores (`ferment.flow.stage`). That only works if the stage is written once,
so standing upstream up lives here rather than in whichever experiment needed
it first. `templ_rel_matches` and `export_refdata` both start from it, and the
second one does not pay for it.

Everything here runs **on the fermenter**, under the runner, with the pushed
checkout as the working directory. The client side of the flow is
`askcos_verify.cli`.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx
from ferment import outbound
from ferment.flow import Handoff, note, stage
from ferment.lab import outcome
from pydantic import BaseModel

from askcos_verify import buyables, datasets, pricer, settings

REPO = Path(os.environ.get("ASKCOS_AMNESIC_REPO") or Path.home() / settings.VM_REPO)
STATE = Path(os.environ.get("FERMENT_STATE") or Path.home() / settings.VM_STATE)
# The volume: upstream's conda environments, Mongo's data, and the seed files
# `data push` sends. One snapshot captures all of it (docs/fermenter.md).
ASKCOS_STATE = Path(os.environ.get("ASKCOS_AMNESIC_STATE") or Path.home() / "ferment" / "askcos")
SERVER = f"http://127.0.0.1:{settings.VM_SERVER_PORT}"
# The module whose answers the comparison is about. Its own port, not the
# gateway's: `record_templ_rel.py` speaks torchserve's `/predictions/<model>`,
# and the gateway applies defaults of its own.
MODULE = "template_relevance"


class Broken(outcome.NeedsChange):
    """Something no amount of waiting fixes: a bad parameter, a missing file,
    or a check that has stopped being able to fail."""

    what = "the experiment or what it was given"


class Deployed(Handoff):
    """Upstream's processes are running. A workload state: a later stage that
    starts from it gets the checkpoint restored.

    Named by the stack's key (`stack.stack_key`) rather than by the commit
    that built it, because a restored deployment was built by whichever run
    reached this state first — the launchers are identical, so the commit
    would be a true fact about a different run and read as a fact about this
    one."""

    key: str
    modules: tuple[str, ...]
    ports: dict[str, int]


class Recorded(BaseModel):
    """One arm's recording, left on the fermenter. The value is small on
    purpose: it is what a checkpoint stores and what a reused stage returns."""

    arm: str
    path: str
    cases: int
    # The half of the recording that holds what the model was asked: canonical
    # SMILES and fingerprint bits. The cut is computed over these rather than
    # over fingerprints recomputed here, so it is taken from the distribution
    # this arm was actually fed. Empty for an arm that keeps no such file.
    inputs: str = ""


def arch() -> str:
    return os.uname().machine


def server(method: str, path: str, body: object = None, timeout: float = 600.0) -> Any:
    """Ask the fermenter's own server something. Returns `Any`: this is JSON
    off the wire, and the stages that read it say what they expect of it."""
    r = httpx.request(method, SERVER + path, json=body, timeout=timeout)
    if r.status_code >= 400:
        raise RuntimeError(f"{method} {path}: {r.status_code} {r.text[:800]}")
    return r.json()


def run(command: str, *, what: str) -> str:
    """Run a shell command in the repo and keep everything it printed.

    The runner has already pointed this process's output at the run's log, so
    printing each line as it arrives is what makes a long build watchable
    through `experiment log`. The whole output is kept and quoted on failure
    for the same reason the client keeps its logs: the line that explains a
    failure is usually a long way above the end.
    """
    note(running=what)
    proc = subprocess.Popen(
        ["bash", "-c", outbound.PRELUDE + command],
        cwd=REPO,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    assert proc.stdout is not None
    out = []
    for line in proc.stdout:
        out.append(line)
        print(line, end="", flush=True)
    code = proc.wait()
    if code != 0:
        raise subprocess.CalledProcessError(code, command, output="".join(out))
    return "".join(out)


def egress() -> bool:
    """Is anyone carrying this VM's outbound connections right now?"""
    with socket.socket() as probe:
        probe.settimeout(1)
        return probe.connect_ex(("127.0.0.1", outbound.VM_PORT)) == 0


# What a command prints when the thing it could not do was reach a host. A
# failure with none of these in it failed for its own reasons, and waiting for
# an attach would only hide it: run 75 sat for nine hours on a page that had
# thrown in its first second.
FETCH_FAILURES = (
    "could not resolve host",
    "couldn't resolve host",
    "unable to download",
    "cannot download",
    "failed to connect",
    "couldn't connect to server",
    "connection refused",
    "network is unreachable",
    "connection timed out",
    "temporary failure in name resolution",
    "econnrefused",
    "enotfound",
    "eai_again",
    "fetch failed",
    "curl: (",
    "error: unable to fetch",
    "error: cannot fetch",
)

#: How long a run waits for an attach before it gives up, in seconds.
ATTACH_WAIT = float(os.environ.get("ASKCOS_VERIFY_ATTACH_WAIT", 30 * 60))


def fetch_failure(output: str) -> str | None:
    """The last line of `output` that reads like a host not reached, if any."""
    for line in reversed(output.splitlines()):
        low = line.lower()
        if any(sign in low for sign in FETCH_FAILURES):
            return line.strip()[:300]
    return None


def run_fetching(command: str, *, what: str, wait: float | None = None) -> str:
    """Run something that may need to fetch, and wait for an attach if it does.

    The VM has no route of its own, so anything that fetches needs someone
    attached. It is tried first regardless, because a store that already has
    everything needs nobody: waiting up front would hang every detached run
    for the sake of the first one.

    If it fails, three things decide what happens. With egress there, it
    failed for its own reasons. With none, and nothing in its output that
    reads like a host not reached, likewise: the failure is raised at once
    and the log says that egress was not what it lacked. Only a failure that
    reads like a fetch is a wait. The wait says which line made it one, and
    ends: after `wait` seconds with nobody attached the run fails with the
    original output, so a detached run is never left waiting on nobody.
    """
    try:
        return run(command, what=what)
    except subprocess.CalledProcessError as failed:
        if egress():
            raise  # Egress was there, so it failed for its own reasons.
        sign = fetch_failure(failed.output or "")
        if sign is None:
            note(failed=f"{what}: exit {failed.returncode}, and not for want of an attach")
            raise
        limit = ATTACH_WAIT if wait is None else wait
        note(waiting=f"{what} could not fetch ({sign}); up to {limit / 60:.0f} min for an attach")
        end = time.monotonic() + limit
        with outcome.waiting(
            f"someone attached to carry this VM's outbound connections ({what} has to fetch): "
            "run `askcos-verify attach`"
        ):
            while not egress():
                if time.monotonic() > end:
                    note(failed=f"{what}: nobody attached in {limit / 60:.0f} min")
                    raise
                time.sleep(10)
        return run(command, what=f"{what}, with egress this time")


def work_path(kind: str, name: str, commit: str, suffix: str = ".json") -> Path:
    """Where a run's own file goes: named by what it is, what it is of, and the
    commit, so a run on other code cannot overwrite a file a checkpoint still
    points at."""
    out = STATE / "recordings"
    out.mkdir(parents=True, exist_ok=True)
    return out / f"{kind}-{name}-{commit[:12]}{suffix}"


def covers_corpus(responses: Path, corpus: Path) -> bool:
    """Does this file already hold an answer for every molecule of `corpus`?

    Not "does it exist": a half-written file from an interrupted run exists
    too, and reusing one would make a recording that silently answers less
    than it claims. The SMILES have to match the corpus exactly, as a set.
    """
    if not responses.exists():
        return False
    try:
        recorded = {case["smiles"] for case in json.loads(responses.read_text())["cases"]}
    except (json.JSONDecodeError, KeyError, TypeError):
        return False
    wanted = {
        line.strip()
        for line in corpus.read_text().splitlines()
        if line.strip() and not line.startswith("#")
    }
    return recorded == wanted


@stage("upstream-stack-{key}", checkpoint=True, uses_stack=False, reads=True)
def upstream_up(key: str, modules: tuple[str, ...], expand_one_url: str = "") -> Deployed:
    """Build upstream's launchers from the pushed checkout and run exactly those.

    Checkpointed because this is the expensive state on the fermenter: six
    conda environments and a seeded Mongo. A later run restores it instead of
    resolving them again.

    Keyed on `stack.stack_key` — the launchers' derivation paths — and not on
    this repository's commit, which is what it used to be. The commit made
    every stage downstream of this one new on every commit, so a docstring
    cost a stack rebuild and a twenty-minute re-seed; the derivation paths
    change exactly when what upstream runs changes.

    `expand_one_url` is an argument rather than something the caller arranges
    afterwards, so it lands in the stage's fingerprint: a stack whose expander
    is a table is not the stack whose expander is upstream's model, and
    restoring one for the other would compare two different things while
    reporting one name. It is in `key` as well, for the same reason.
    """
    body: dict[str, object] = {"modules": list(modules)}
    if expand_one_url:
        body["expand_one_url"] = expand_one_url
    deployed = server("POST", "/askcos/stack", body, timeout=3600)
    ports = {name: int(spec["port"]) for name, spec in (deployed.get("specs") or {}).items()}
    wait_until_up(modules)
    return Deployed(key=key, modules=modules, ports=ports)


def wait_until_up(modules: tuple[str, ...], timeout: float = 3600, grace: float = 90) -> None:
    """Wait for the deployed processes to say they are ready.

    The deploy returns as soon as the launchers are recorded, because a first
    start resolves conda environments and no HTTP client should hold that
    open. Readiness is each process's own probe, on the board.

    **A module the board has never heard of is not slow, it is absent**, and
    waiting cannot fix it. Run 34 waited the full hour on
    `mongo=None, gateway=None, mcts=None` while the workload the restore
    started was somebody else's; the state that mattered was in the word
    `None`, three lines up, printed every twenty seconds. So an unregistered
    module is given `grace` — enough for process-compose to list the new
    processes after a restart — and then it is an error that says what is
    running instead.
    """
    deadline = time.monotonic() + timeout
    patience = time.monotonic() + grace
    while True:
        board = server("GET", "/board", timeout=60)
        states = {s["name"]: s.get("state") for s in board.get("services") or []}
        waiting = [m for m in modules if states.get(m) != "up"]
        if not waiting:
            note(upstream="ready", services=", ".join(sorted(states)))
            return
        absent = [m for m in modules if m not in states]
        if absent and time.monotonic() > patience:
            raise Broken(
                f"the workload does not include {', '.join(absent)}: it is running "
                f"{', '.join(sorted(states)) or 'nothing'}. Whatever deployed last is "
                f"what is registered — deploy the stack this flow asks for before "
                f"waiting on it."
            )
        if time.monotonic() > deadline:
            raise RuntimeError(f"upstream did not come up within {timeout:.0f}s: {states}")
        note(upstream_starting=", ".join(f"{m}={states.get(m)}" for m in waiting))
        time.sleep(20)


class Seeded(Handoff):
    """Mongo holds upstream's reference data, from these files. A workload
    state, like `Deployed`, and that is the point: a later stage that starts
    from it gets the *seeded* volume restored.

    Why this exists as a handoff rather than a value. `export_refdata` first
    started from `Deployed`, and restoring that handoff rolled the volume back
    to the moment the stack came up — before the seed. Mongo then held the
    four documents it had held in October, the shelf found a claim for exactly
    that inventory, and the run reported success having exported nothing. The
    lesson is in the dependency: a flow that needs the data has to say so by
    starting from the state that has it.
    """

    key: str  # the files and their digests, hashed: see `seed_key`
    profile: str
    documents: int
    collections: dict[str, int]
    # What was running when the data was loaded, and where it listens. Carried
    # because a stage that starts from this state still has to wait for the
    # services and then talk to them, and it should not have to be told
    # separately what `Deployed` already knew.
    modules: tuple[str, ...]
    ports: dict[str, int]


def data_root() -> Path:
    """Where `data push` puts seed files, on the volume."""
    return ASKCOS_STATE / "data" / "db"


def catalogue_path(key: str, name: str = "buyables") -> Path:
    """Where a converted reference catalogue goes: beside a run's recordings,
    **not** on the workload's volume.

    The first version of this put it next to the seed files it was built from,
    under `ASKCOS_STATE`, on the reasoning that this is data rather than an
    answer. Run 45 refuted that. The volume is what a checkpoint snapshots, so
    restoring an earlier checkpoint -- which every run does, to get back to the
    seeded state -- deletes files a later checkpoint created. The conversion
    stage is keyed on the seed digest and the conversion's source, so run 45
    reused run 44's result, got back two paths, and found neither file: the
    rollback had removed them after the stage that wrote them was already
    considered done.

    So the rule this encodes: **a stage's output must live where that stage's
    own reuse rule is true.** A conversion keyed on the seed survives rollbacks
    in the flow's bookkeeping, so its files have to survive them on disk too.
    `STATE` does; the volume does not, and that is the volume's whole purpose.

    Named by the seed digest rather than by a commit, because what it holds is
    decided by the files and the conversion, and `code=` carries the
    conversion -- and this module, which decides where it lands -- into the
    stage's fingerprint.
    """
    out = STATE / "catalogue"
    out.mkdir(parents=True, exist_ok=True)
    return out / f"{name}-{key}.parquet"


def digest_of(path: Path, chunk: int = 1 << 20) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(chunk):
            digest.update(block)
    return digest.hexdigest()


def present(names: list[str]) -> list[tuple[str, str]]:
    """The named files that are on this fermenter, with their digests, in the
    order given — which matters, because the buyables upsert into one another
    and the order decides whose price survives for a shared compound."""
    root = data_root()
    found = []
    for name in names:
        path = root / name
        if not path.exists():
            raise Broken(
                f"{name} is not on this fermenter. Send it from the drive first:\n"
                f"  nix run ./verify# -- data push <fermenter> --profile <profile>"
            )
        found.append((name, digest_of(path)))
    return found


def seed_key(files: list[tuple[str, str]]) -> str:
    """A name for exactly these files with exactly these contents."""
    import hashlib

    canonical = json.dumps(files, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


@stage("seeded-{key}", checkpoint=True, uses_stack=False, reads=True)
def seeded(
    start: Deployed,
    key: str,
    profile: str,
    files: tuple[tuple[str, str], ...],
    mongo_url: str = "mongodb://127.0.0.1:27017",
    forget_files: bool = False,
    batch: int = 2_000,
) -> Seeded:
    """Make Mongo hold exactly these files, and nothing else the manifest knows.

    `start` is the deployment handoff, unread: what it does is restore the
    stack this stage needs. `key` and `files` are arguments so the digests are
    in the fingerprint — the same profile loaded from different bytes is not
    the same stage.

    **Every collection in the manifest is dropped first** (`seed.wipe`), not
    only the ones being loaded. Loading alone would make the stage additive,
    and the volume it starts from is whatever the stack's checkpoint held: run
    25 asked for a profile with no catalogues and got a search that stopped on
    prices, because 739,719 buyables were still there from a run two commits
    earlier, under a key that claimed the state was three files. A key is only
    worth having if the same key means the same Mongo.

    `forget_files` defaults to off, and the reason is the key. Another flow
    that wants to start from this state has to name it, naming it means
    hashing the files and their digests, and that cannot be done once the
    files are gone. Deleting them saved 47 MB on a 300 GiB volume and cost
    the ability to refer to the state they produced.
    """
    from pymongo import MongoClient

    from askcos_verify import datasets, seed

    wait_until_up(start.modules)
    client: MongoClient = MongoClient(mongo_url, serverSelectionTimeoutMS=30_000)
    client.server_info()  # fail here, with a connection error, not mid-load

    root = data_root()
    names = [name for name, _ in files]
    dropped = seed.wipe(client, datasets.BY_NAME, databases=client.list_database_names())
    note(wiped=", ".join(dropped) or "nothing", why="the load decides the state, absences included")
    loaded = []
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
            batch=batch,
        )
        note(loaded=name, documents=result.documents, unkeyed=result.unkeyed)
        loaded.append(result)
        if forget_files:
            (root / name).unlink(missing_ok=True)

    collections = {}
    for dataset in {datasets.BY_NAME[n].collection: datasets.BY_NAME[n] for n in names}.values():
        collections[f"{dataset.database}.{dataset.collection}"] = client[dataset.database][
            dataset.collection
        ].count_documents({})
    note(collections=json.dumps(collections), forgot_files=forget_files)
    return Seeded(
        key=key,
        profile=profile,
        documents=sum(r.documents for r in loaded),
        collections=collections,
        modules=start.modules,
        ports=start.ports,
    )


def buyables_files(found: list[tuple[str, str]]) -> tuple[tuple[str, str], ...]:
    """Of the seed files present, the ones the pricer's collection is loaded from."""
    return tuple(
        (name, digest)
        for name, digest in found
        if f"{datasets.BY_NAME[name].database}.{datasets.BY_NAME[name].collection}"
        == pricer.COLLECTION
    )


@stage(
    "expand-one-catalogue-{key}", checkpoint=True, uses_stack=False, reads=True, code=(buyables,)
)
def catalogue(start: Seeded, key: str, files: tuple[tuple[str, str], ...]) -> str:
    """The catalogue a live arm prices from: the slim Parquet a page fetches.

    Built from the files Mongo was seeded from, by the conversion
    `pricer_matches` holds against the collection row for row
    (`buyables.collapse`, upsert on `_id` in load order). That experiment is
    where the conversion is judged; this stage only needs its output, and
    writes it beside the run's recordings for the reason `catalogue_path`
    gives.
    """
    root = data_root()
    ordered = [(name, root / name) for name, _ in files]
    if not ordered:
        raise Broken(
            "the profile named no buyables files, so the live arm would price everything at "
            f"zero while upstream reads a seeded catalogue: use a priced profile "
            f"({', '.join(sorted(datasets.PROFILES))})"
        )
    rows, census = buyables.collapse(ordered)
    slim = buyables.write(rows, catalogue_path(key, "buyables-slim"), columns=buyables.ANSWER)
    note(catalogue=str(slim), rows=census.rows, megabytes=f"{slim.stat().st_size / 1e6:.2f}")
    return str(slim)
