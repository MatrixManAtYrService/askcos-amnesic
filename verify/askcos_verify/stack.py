"""What the fermenter runs: upstream's modules, Mongo and the gateway.

Every process is a launcher this repo's own flake builds
(`nix/upstream/default.nix`), so standing the stack up is `nix build` plus
process-compose, and the list of what exists comes from the flake as data
(`#upstream-specs`) rather than from a copy kept here. A module added upstream
shows up without this file changing.

A deployment is recorded as `stack.json` **on the volume**: the commit it was
built from, and the store path of each launcher. The server reads it to say
what the workload's processes are.

On the volume and not beside the fermenter's own state, because the record
names environments that live on the volume, and the two have to travel
together. Run 34 is what that costs otherwise: it asked for the tree-search
stack, flow found that stack's checkpoint, restored the volume for it — and
started `fast_filter`, because `fast_filter` was what the last deployment
(run 33, a different experiment) had recorded, and the record was outside
everything a checkpoint rolls back. The run then waited an hour for three
services nobody had started.
"""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path

from ferment.board import Service
from ferment.procompose import Process

NIX = ["nix", "--extra-experimental-features", "nix-command flakes"]
# Written into the pushed checkout by the client (askcos_verify.cli), because
# the push leaves the repo's `.git` behind.
PUSHED_COMMIT = ".pushed-commit"
# First start resolves upstream's conda environments (minutes, gigabytes), so a
# module gets an hour before it counts as failed. nix/upstream allows the same.
READY_INITIAL_DELAY = 5
READY_PERIOD = 5
READY_FAILURES = 720


def _tcp_probe(port: int) -> str:
    """Ready when something answers on the port. bash's /dev/tcp, so the guest
    needs no netcat."""
    return f"timeout 3 bash -c 'exec 3<>/dev/tcp/127.0.0.1/{port}'"


def _no_proxy_env() -> dict[str, str]:
    """NO_PROXY as the fermenter set it, plus 0.0.0.0."""
    inherited = (
        os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or "localhost,127.0.0.1,::1"
    )
    hosts = [h for h in (p.strip() for p in inherited.split(",")) if h]
    if "0.0.0.0" not in hosts:
        hosts.append("0.0.0.0")
    joined = ",".join(hosts)
    return {"NO_PROXY": joined, "no_proxy": joined}


def _ready_probe(spec: dict) -> str:
    """How this module says it is ready. A port probe is the fallback, not the
    standard: torchserve binds its port before it forks the worker that loads
    the model, so a port probe passes while the model is crash-looping, and
    the first real request comes back as a non-JSON 500. A spec that knows
    better carries `ready` (from nix/upstream/modules.nix), and that wins."""
    return spec.get("ready") or _tcp_probe(spec["port"])


@dataclass(frozen=True)
class Deployment:
    commit: str
    specs: dict[str, dict]  # name -> {port, depends_on, launcher}, from the flake
    launchers: dict[str, str]  # name -> store path of the launcher package
    # Where the gateway sends one-step expansion, if not to upstream's own
    # service (`EXPAND_ONE_URL`, read by the config overlay in
    # nix/upstream/modules.nix). Part of the deployment and not of a request,
    # because it changes what every answer from this stack means: `stack show`
    # prints it, and a stage that stood the stack up is fingerprinted on it.
    expand_one_url: str | None = None

    def to_dict(self) -> dict:
        return {
            "commit": self.commit,
            "specs": self.specs,
            "launchers": self.launchers,
            "expand_one_url": self.expand_one_url,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> Deployment:
        return cls(
            commit=raw["commit"],
            specs=raw["specs"],
            launchers=raw["launchers"],
            expand_one_url=raw.get("expand_one_url"),
        )

    @property
    def names(self) -> list[str]:
        return sorted(self.launchers)


def _nix(args: list[str], cwd: Path | None = None) -> str:
    out = subprocess.run(NIX + args, cwd=cwd, text=True, capture_output=True)
    if out.returncode != 0:
        raise RuntimeError(f"nix {shlex.join(args)} failed: {(out.stderr or '').strip()[-2000:]}")
    return out.stdout.strip()


def build(repo: Path, modules: list[str] | None = None, expand_one_url: str | None = None) -> Deployment:
    """Build the launchers for `modules` (default: everything the flake knows)
    out of the checkout at `repo`. Slow the first time, and it needs egress:
    run it while a client is attached."""
    flake = f"path:{repo}"
    specs = json.loads(
        Path(
            _nix(["build", "--no-link", "--print-out-paths", f"{flake}#upstream-specs"])
        ).read_text()
    )
    wanted = sorted(specs) if modules is None else modules
    unknown = [m for m in wanted if m not in specs]
    if unknown:
        raise RuntimeError(
            f"no such module(s) in the flake: {', '.join(unknown)}; it has {', '.join(sorted(specs))}"
        )
    launchers = {
        name: _nix(
            ["build", "--no-link", "--print-out-paths", f"{flake}#{specs[name]['launcher']}"]
        )
        for name in wanted
    }
    return Deployment(
        commit=pushed_commit(repo), specs=specs, launchers=launchers, expand_one_url=expand_one_url
    )


def launcher_derivations(repo: Path, modules: list[str]) -> dict[str, str]:
    """The `.drv` path of each module's launcher, without building anything.

    `nix eval` rather than `nix build`: a derivation path is the hash of
    everything that goes into making the launcher — the pinned source of the
    module, its conda spec, the scripts in `nix/upstream/` — so two checkouts
    that would build the same stack have the same paths, and two that would
    not, do not. That is the question a checkpoint key needs answered, and
    answering it costs an evaluation rather than six conda environments.

    Checked by hand on this repository, because the whole value of the key is
    in where it draws the line: editing a test, or adding a comment to
    `nix/upstream/modules.nix`, leaves the gateway's derivation path alone,
    while adding one line to the gateway's generated config moves it.
    """
    flake = f"path:{repo}"
    return {
        name: _nix(["eval", "--raw", f"{flake}#upstream-{name}.drvPath"]) for name in sorted(modules)
    }


def stack_key(repo: Path, modules: list[str], expand_one_url: str = "") -> str:
    """A short name for "this stack, built from this checkout".

    Used instead of the pushed commit to key the stack's checkpoint. The
    commit is the wrong key, and expensively so: every commit to this
    repository — a docstring, a test, a lens — gave the stage a new name, so
    the stack was rebuilt and Mongo re-seeded, about twenty minutes, for
    changes that cannot touch what upstream runs. Runs 20 and 21 each paid it.

    The expander's URL is in the key for the reason it is in `upstream_up`'s
    arguments: a stack whose one-step model is a table is not the stack whose
    one-step model is upstream's, and restoring one for the other would
    compare two different things under one name.

    `record` names where the deployment is written, and it is in the key
    because a checkpoint taken while the record lived beside the fermenter's
    state does not contain the record at all — restoring it would put the
    environments back and leave the workload as whoever deployed last. That
    is the run-34 failure (see the module docstring), and the one-time price
    of fixing it is that every stack checkpoint taken before the move is
    unreachable, which is the correct price: those checkpoints cannot say
    what they are a checkpoint *of*.
    """
    drvs = launcher_derivations(repo, modules)
    material = "\n".join(f"{name}={drv}" for name, drv in drvs.items())
    material += f"\nexpand_one_url={expand_one_url}"
    material += "\nrecord=volume"
    return hashlib.sha256(material.encode()).hexdigest()[:16]


def pushed_commit(repo: Path) -> str:
    """What the client says it pushed (PUSHED_COMMIT, written by `deploy`).

    The push leaves no `.git` behind, so the VM can't work this out itself. A
    deployment that can't name its commit says so rather than guessing: an arm
    keyed on a commit must not be keyed on a lie.
    """
    marker = repo / PUSHED_COMMIT
    if marker.exists():
        return marker.read_text().strip() or "unknown"
    return "unknown"


class AskcosStack:
    """The workload: whatever the recorded deployment says, with
    `$ASKCOS_AMNESIC_STATE` pointed at the volume so the environments and
    Mongo's data are inside the checkpoints."""

    def __init__(self, state: Path, askcos_state: Path):
        self.state = state
        self.askcos_state = askcos_state
        # On the volume: see the module docstring. A restore has to be able to
        # change what the workload *is*, not only what it has stored.
        self.path = askcos_state / "stack.json"

    def deployment(self) -> Deployment | None:
        if not self.path.exists():
            return None
        return Deployment.from_dict(json.loads(self.path.read_text()))

    def record(self, deployment: Deployment) -> None:
        self.askcos_state.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(deployment.to_dict(), indent=2, sort_keys=True))
        tmp.replace(self.path)

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)

    def processes(self) -> list[Process]:
        deployment = self.deployment()
        if deployment is None:
            return []
        env = {
            "ASKCOS_AMNESIC_STATE": str(self.askcos_state),
            "HOME": str(Path.home()),
            # A fermenter denies the VM egress and points everything at the
            # client's proxy, exempting the loopback names in NO_PROXY.
            # Upstream's module config addresses its own services as
            # `http://0.0.0.0:<port>`, which is loopback on Linux but is not
            # one of those names — so the gateway's internal call to a module
            # goes out to the proxy, is refused as off-allowlist, and comes
            # back as a non-JSON body that upstream reports only as
            # `response.json()` raising. Nothing about it looks like a proxy.
            **_no_proxy_env(),
        }
        if deployment.expand_one_url:
            env["EXPAND_ONE_URL"] = deployment.expand_one_url
        out = []
        for name in deployment.names:
            spec = deployment.specs[name]
            launcher = spec["launcher"]
            # Only depend on processes this deployment actually runs: a
            # subset-of-the-stack arm (just the gateway and one module) is a
            # legitimate thing to ask for.
            depends_on = [d for d in spec.get("depends_on", []) if d in deployment.launchers]
            out.append(
                Process(
                    name,
                    f"exec {shlex.quote(deployment.launchers[name])}/bin/{launcher}",
                    env=env,
                    # Every process gets a working directory of its own
                    # choosing, because inheriting one is a trap: a push does
                    # `rm -rf` on the checkout and extracts a new one, so a
                    # supervisor started before a push sits in a deleted
                    # directory, and every launcher it starts inherits it.
                    # `getcwd` then fails, which bash survives with a warning
                    # and libmamba does not ("cannot get current path"). Home
                    # is the one directory here that no push and no checkpoint
                    # restore ever replaces. The launcher cds to its own work
                    # tree straight afterwards.
                    working_dir=str(Path.home()),
                    depends_on=depends_on,
                    readiness_exec=_ready_probe(spec),
                    readiness_initial_delay=READY_INITIAL_DELAY,
                    readiness_period=READY_PERIOD,
                    readiness_failures=READY_FAILURES,
                    # ferment's Process has no restart cap, and `on_failure`
                    # without one is a trap here: a module that cannot start at
                    # all (a bad environment, a missing weight file) span 1971
                    # times in an hour and buried its first error. A module
                    # that exits is a verdict, so let it stay exited; only
                    # mongo retries, where the usual cause is a port its
                    # previous run has not finished releasing.
                    restart="on_failure" if name == "mongo" else "no",
                )
            )
        return out

    def services(self) -> list[Service]:
        """What an attached person can open or connect to (ferment.board)."""
        deployment = self.deployment()
        specs = deployment.specs if deployment else {}
        names = deployment.names if deployment else []
        return [
            Service(
                name=name,
                label=name,
                port=specs[name]["port"],
                scheme="mongodb" if name == "mongo" else "http",
            )
            for name in names
        ]
