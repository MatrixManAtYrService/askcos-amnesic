"""The fermenter's server: runs ON THE VM. What a client talks to.

ferment's own app (the clock, checkpoints, the board, logs), plus:

- `/askcos/stack`, which builds this repo's upstream launchers and relaunches
  the workload as exactly those processes (askcos_verify.stack);
- `/gateway`, a proxy to upstream's gateway, so a lens or a curl reaches the
  real API through the attach's tunnel;
- `/experiments`, which runs an experiment script in a systemd unit of its own,
  so it survives the client detaching.

The clock is the VM's own, on real time: nothing in the retro working set reads
the date, and the split-VM arrangement ferment offers for a faked clock is not
used here (../FERMENT.md).
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from collections.abc import Callable
from pathlib import Path, PurePosixPath

import uvicorn
from fastapi import HTTPException, Request
from ferment.agent.client import AgentClient
from ferment.experiments import experiments_router
from ferment.server.app import create_app
from ferment.server.proxy import proxy_router
from ferment.server.time_control import TimeController
from ferment.volume import VolumeSnapshots
from pydantic import BaseModel

from askcos_verify import stack as stack_mod
from askcos_verify.settings import VM_AGENT_PORT, VM_REPO, VM_SERVER_PORT

GATEWAY = "gateway"


class Deploy(BaseModel):
    """Which of upstream's processes to run. `modules` omitted: all of them.

    `expand_one_url`: where the gateway sends one-step expansion. Omitted,
    upstream's own expand_one service answers it, as shipped. Given, it is
    whatever is listening there — the verification flow points it at a fixed
    table so that a tree-search comparison is about the search
    (`askcos_verify.expander`).
    """

    modules: list[str] | None = None
    expand_one_url: str | None = None


def _digest_of(path: Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(chunk):
            digest.update(block)
    return digest.hexdigest()


def systemd_launch(
    repo: Path, python: str, server_url: str, state: Path, askcos_state: Path
) -> tuple[Callable, Callable, Callable]:
    """Start, check and stop an experiment runner as a transient systemd unit,
    the way bootstrap.sh starts this server.

    The runner gets the same two state directories as this server, and that is
    not housekeeping. `$ASKCOS_AMNESIC_STATE` is where upstream's launchers
    keep their conda environments, and it is a symlink into the volume a
    checkpoint snapshots. Without it in the unit's environment, an experiment
    that runs one of those launchers — `upstream-python-template_relevance`,
    say, to ask upstream's own RDKit about the corpus — resolves a *second*
    copy of a multi-gigabyte environment under the default XDG path, where no
    checkpoint can capture it and every later run pays for it again. Observed
    doing exactly that on the first run of `templ_rel_matches`."""

    def unit(run: Path) -> str:
        return f"askcos-experiment-{run.name}"

    def ids(flag: str) -> str:
        return subprocess.run(
            ["id", flag], capture_output=True, text=True, check=True
        ).stdout.strip()

    def launch(run: Path) -> None:
        subprocess.run(
            ["sudo", "systemctl", "reset-failed", f"{unit(run)}.service"], capture_output=True
        )
        subprocess.run(
            ["sudo", "systemd-run", "--quiet", "--collect", f"--unit={unit(run)}",
             f"--uid={ids('-u')}", f"--gid={ids('-g')}", f"--working-directory={repo}",
             f"--setenv=HOME={Path.home()}", "--setenv=PATH=/run/wrappers/bin:/run/current-system/sw/bin",
             f"--setenv=PYTHONPATH={repo / 'verify'}", f"--setenv=FMNT_SERVER_URL={server_url}",
             f"--setenv=FERMENT_STATE={state}", f"--setenv=ASKCOS_AMNESIC_STATE={askcos_state}",
             python, "-m", "ferment.lab.runner", str(run)],
            check=True, capture_output=True, text=True,
        )  # fmt: skip

    def alive(run: Path) -> bool:
        r = subprocess.run(
            ["systemctl", "is-active", f"{unit(run)}.service"], capture_output=True, text=True
        )
        return r.stdout.strip() in ("active", "activating")

    def stop(run: Path) -> None:
        subprocess.run(["sudo", "systemctl", "stop", f"{unit(run)}.service"], capture_output=True)

    return launch, alive, stop


def build_app():
    state = Path(os.environ.get("FERMENT_STATE", Path.home() / "ferment" / "state"))
    repo = Path.home() / VM_REPO
    agent = AgentClient(f"http://127.0.0.1:{VM_AGENT_PORT}")
    askcos_state = Path(os.environ.get("ASKCOS_AMNESIC_STATE", Path.home() / "ferment" / "askcos"))
    workload = stack_mod.AskcosStack(state, askcos_state)
    controller = TimeController(
        workload,
        agent,
        state,
        # One checkpoint part: the volume that holds the conda environments,
        # the per-module working copies and Mongo's data (askcos_verify.agent).
        versioned=[VolumeSnapshots(agent)],
        provenance="upstream",
        # Restores put the data back, not the clock. Nothing here reads the
        # date (FERMENT.md's decision table), and a stage restored ten minutes
        # after it was taken would leave the guest ten minutes behind — which
        # is how a run came to report `seconds: -127`. Said here rather than
        # left to the default, because correcting a drifted clock goes through
        # `POST /time` as well, and that would otherwise turn this back on.
        restore_clock=False,
    )
    app = create_app(controller, title="askcos fermenter", services=workload.services)

    @app.get("/askcos/stack")
    def current_stack():
        deployment = workload.deployment()
        return (
            deployment.to_dict() if deployment else {"commit": None, "launchers": {}, "specs": {}}
        )

    @app.post("/askcos/stack")
    def deploy_stack(req: Deploy):
        """Build the launchers from the pushed checkout and run exactly those.
        Slow the first time (nix fetches), and the modules then resolve their
        conda environments on first start: `GET /board` shows the wait."""
        try:
            deployment = stack_mod.build(repo, req.modules, req.expand_one_url)
        except RuntimeError as e:
            raise HTTPException(422, str(e)) from e
        workload.record(deployment)
        # Don't wait: a first start resolves six conda environments, which is
        # far longer than any HTTP client should hold. The board, and each
        # process's readiness, say how it's going.
        controller.relaunch(wait_ready=False)
        return deployment.to_dict()

    @app.put("/askcos/data/{name:path}")
    async def receive_data(name: str, request: Request):
        """Receive one of upstream's seed files, streamed, and say what arrived.

        The file lands on the btrfs volume, so a checkpoint taken afterwards
        holds it and a restore brings it back without another push. It is the
        *stash* on the client's drive that is the durable copy, though: this is
        a cache of it, and a seed stage may delete it once Mongo holds the
        loaded form (`askcos_verify.seed`).

        Streamed rather than read whole: the largest file is 405 MB gzipped,
        and a server that buffered it would hold it twice.
        """
        safe = PurePosixPath(name)
        if safe.is_absolute() or ".." in safe.parts or not safe.parts:
            raise HTTPException(422, f"not a name a file can have: {name!r}")
        target = askcos_state / "data" / "db" / safe
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + ".part")
        digest, size = hashlib.sha256(), 0
        try:
            with part.open("wb") as f:
                async for chunk in request.stream():
                    f.write(chunk)
                    digest.update(chunk)
                    size += len(chunk)
            part.replace(target)
        except Exception:
            part.unlink(missing_ok=True)
            raise
        # The digest is computed here, from what actually arrived, so the
        # client can compare it with the one it has on the drive: an upload
        # that lost bytes is then an error rather than a seeded fermenter
        # holding half a catalog.
        return {"name": str(safe), "path": str(target), "bytes": size, "sha256": digest.hexdigest()}

    @app.get("/askcos/data")
    def list_data():
        """What seed files this fermenter holds, with their digests."""
        root = askcos_state / "data" / "db"
        if not root.is_dir():
            return {"root": str(root), "files": []}
        files = []
        for path in sorted(root.rglob("*")):
            if path.is_file() and not path.name.endswith(".part"):
                files.append({
                    "name": str(path.relative_to(root)),
                    "bytes": path.stat().st_size,
                    "sha256": _digest_of(path),
                })  # fmt: skip
        return {"root": str(root), "files": files}

    @app.post("/askcos/stack/restart")
    def restart_stack():
        """Stop and start the recorded stack, without rebuilding anything.

        The reason this exists rather than re-posting the deployment: the
        gateway memoizes module answers in Mongo and drops that database when
        it starts (upstream's `utils/cache.py`), so a restart is the supported
        way to ask it for an uncached answer. A comparison that wants two
        independent runs of the same search needs exactly that.
        """
        if workload.deployment() is None:
            raise HTTPException(409, "nothing is deployed to restart")
        controller.relaunch(wait_ready=False)
        return {"restarted": True}

    @app.delete("/askcos/stack")
    def teardown_stack():
        """Stop the stack and forget it. The volume, and so the environments
        and the data, stay: deploying again starts warm."""
        workload.clear()
        controller.stop()
        return {"stopped": True}

    # Upstream's gateway, as a lens or a person reaches it: through the server,
    # which an attach already tunnels. The gateway routes by path itself.
    app.include_router(proxy_router(f"/{GATEWAY}", f"http://127.0.0.1:{_gateway_port(workload)}"))

    runner = systemd_launch(
        repo, _python(), f"http://127.0.0.1:{VM_SERVER_PORT}", state, askcos_state
    )
    app.include_router(experiments_router(state, *runner, render_cwd=repo))
    return app


def _gateway_port(workload: stack_mod.AskcosStack) -> int:
    """The gateway's port from the flake's own data, when a deployment has it;
    upstream's default otherwise, so the route exists before the first deploy."""
    deployment = workload.deployment()
    if deployment and GATEWAY in deployment.specs:
        return int(deployment.specs[GATEWAY]["port"])
    return 9100


def _python() -> str:
    """This interpreter, for the runner's unit (which gets no PATH of ours)."""
    import sys

    return sys.executable


def main() -> None:
    uvicorn.run(build_app(), host="127.0.0.1", port=VM_SERVER_PORT)


if __name__ == "__main__":
    main()
