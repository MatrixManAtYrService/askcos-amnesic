"""Defaults, ports and VM paths, shared by the client CLI and the VM side.

The client's config is `~/.config/ferment/config.toml` (ferment.config), with
the defaults below written on first run. `[hosts.NAME]` names a machine that
can host fermenters; `fermenter create --host NAME` picks one.
"""

from __future__ import annotations

import getpass

from ferment import config

DEFAULT_CONFIG: dict = {
    # hosts: machines that host fermenters, by name. Each is a provider's
    # settings (lima: host, limactl, cpus, memory_gib, disk_gib, vm_type,
    # image, qemu, lima_home, cache_root, cache_locations) plus `outbound`,
    # the hosts its VMs may reach through an attached client because that
    # machine's network gives them no egress of their own.
    "hosts": {},
    # fermenters: which host each one is on. Written by create.
    "fermenters": {},
    "fermenter": {
        # Hardware we own, and a fermenter here holds a seeded Mongo and six
        # resolved conda environments: a delete-me date would throw that away.
        "ttl": "never",
        # Kept on the VM host across fermenters: nix (a signed binary cache
        # for the VM's own closure), data (fragments: conda and pip
        # downloads), shelf (blobs, claims, archived checkpoints).
        "caches": ["nix", "data", "shelf"],
        # One VM, on real time. The split exists to keep builds and TLS away
        # from a faked clock, and nothing here reads the date (docs/fermenter.md).
        "split": False,
        # Hosts the VM reaches through this machine while deploy or attach
        # runs. A host's own `outbound` wins: it is that network that has no
        # egress.
        "outbound": [],
        "outbound_ca": "",
    },
    "hub": {"store": ""},
}

# On the VM, bound to its loopback and reached through an attach's tunnel.
VM_SERVER_PORT = 8400
VM_WORKLOAD_PC_PORT = 8401
VM_AGENT_PORT = 8402
# The client end of the tunnel. One fermenter at a time from one machine is
# enough here; ferment.attachments hands out pairs when that stops being true.
CLIENT_PORT = 43104

# Where things live on the VM, under the ssh user's home. Relative because
# `ssh.push_dir` takes its destination that way and because the ssh user lands
# in its home; pass any of them through `vm()` before putting one in a shell
# command, since a command that `cd`s first would otherwise resolve it
# somewhere else entirely.
VM_ROOT = "ferment"
VM_SRC = f"{VM_ROOT}/src"
VM_STATE = f"{VM_ROOT}/state"
VM_REPO = f"{VM_SRC}/askcos2_amnesic"
VM_VERIFY = f"{VM_REPO}/verify"
# $ASKCOS_AMNESIC_STATE on the VM: upstream's conda environments *and* Mongo's
# dbpath live under it (nix/upstream/default.nix), which is why one volume
# directory covers both. It is a symlink into the agent's btrfs volume, so a
# checkpoint holds the data and the environments together.
VM_ASKCOS_STATE = f"{VM_ROOT}/askcos"
# The name of that directory inside the volume (ferment.volume dirs).
VOLUME_DIR = "askcos"


def vm(path: str) -> str:
    """Anchor a VM path to the ssh user's home, for use in a shell command.

    The constants above are relative, and every command that runs from the
    home directory is fine with that. One that `cd`s somewhere first is not:
    `tab digest` has to `cd` into the repo to reach the flake, and wrote its
    digest into the checkout instead of the state directory until this
    existed. `$HOME` is quoted rather than expanded here because the client
    does not know the VM's home, and the shell on the far side does."""
    return f'"$HOME"/{path}'


def load_config() -> dict:
    return config.load(DEFAULT_CONFIG)


def owner() -> str:
    return getpass.getuser()
