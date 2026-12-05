"""The workload agent: runs ON THE VM, next to the server.

It owns the btrfs volume that checkpoints are snapshots of, and the
process-compose instance the workload runs under. One VM here, so the agent
and the server are neighbours (ferment's docs/split-vms.md describes the split
this project doesn't use).

The volume holds one directory, `askcos`, which is `$ASKCOS_AMNESIC_STATE`:
upstream's resolved conda environments, its per-module working copies, and
Mongo's dbpath are all under it (nix/upstream/default.nix). So one snapshot
captures the slow-to-make state in full — environments and reference data
together — and a restore puts back a consistent pair.
"""

from __future__ import annotations

import os
from pathlib import Path

import uvicorn
from ferment.agent.app import create_agent_app
from ferment.procompose import WorkloadSupervisor
from ferment.volume import Volume

from askcos_verify.settings import VM_AGENT_PORT, VM_WORKLOAD_PC_PORT, VOLUME_DIR


def state_dir() -> Path:
    return Path(os.environ.get("FERMENT_STATE", Path.home() / "ferment" / "state"))


def askcos_state() -> Path:
    """Where the workload expects `$ASKCOS_AMNESIC_STATE`; the volume moves it."""
    return Path(os.environ.get("ASKCOS_AMNESIC_STATE", Path.home() / "ferment" / "askcos"))


def build_app():
    state = state_dir()
    volume = Volume(state, {VOLUME_DIR: askcos_state()})
    return create_agent_app(
        WorkloadSupervisor(state / "workload", VM_WORKLOAD_PC_PORT, log_dir=state / "logs"),
        # No MySQL: this workload's database is Mongo, which is one of its own
        # processes and lives on the volume like everything else.
        database=None,
        volume=volume,
        artifacts=state / "artifacts",
    )


def main() -> None:
    uvicorn.run(build_app(), host="127.0.0.1", port=VM_AGENT_PORT)


if __name__ == "__main__":
    main()
