"""What the fermenter will run, checked without a fermenter.

`stack.build` needs nix and a checkout; everything after it is plain data, and
that is what goes wrong quietly: a process pointed at the wrong state
directory, or waiting forever on a dependency this arm doesn't run.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from askcos_verify import stack
from askcos_verify.stack import AskcosStack, Deployment, pushed_commit

SPECS = {
    "mongo": {"port": 27017, "depends_on": [], "launcher": "upstream-mongo"},
    "gateway": {"port": 9100, "depends_on": ["mongo"], "launcher": "upstream-gateway"},
    "template_relevance": {
        "port": 9410,
        "depends_on": [],
        "launcher": "upstream-template_relevance",
    },
}


def deployment(*names: str) -> Deployment:
    return Deployment(
        commit="c0ffee",
        specs=SPECS,
        launchers={name: f"/nix/store/fake-{name}" for name in names},
    )


def test_processes_point_at_the_volume(tmp_path: Path) -> None:
    state, askcos = tmp_path / "state", tmp_path / "askcos"
    stack = AskcosStack(state, askcos)
    stack.record(deployment("mongo", "gateway"))
    procs = {p.name: p for p in stack.processes()}
    assert set(procs) == {"gateway", "mongo"}
    # Everything slow — the conda environments, the working copies, Mongo's
    # data — has to land under the directory the snapshots cover.
    for p in procs.values():
        assert p.env["ASKCOS_AMNESIC_STATE"] == str(askcos)
    assert procs["mongo"].command.endswith("/bin/upstream-mongo")
    assert procs["gateway"].depends_on == ["mongo"]
    assert "27017" in (procs["mongo"].readiness_exec or "")


def test_a_subset_does_not_wait_for_what_it_does_not_run(tmp_path: Path) -> None:
    # An arm that runs one module and the gateway, without Mongo, must start:
    # process-compose waits forever for a dependency that was never deployed.
    stack = AskcosStack(tmp_path / "state", tmp_path / "askcos")
    stack.record(deployment("gateway", "template_relevance"))
    procs = {p.name: p for p in stack.processes()}
    assert procs["gateway"].depends_on == []


def test_no_deployment_means_no_processes(tmp_path: Path) -> None:
    stack = AskcosStack(tmp_path / "state", tmp_path / "askcos")
    assert stack.processes() == []
    assert stack.services() == []
    stack.record(deployment("mongo"))
    stack.clear()
    assert stack.processes() == []


def test_deployment_round_trips(tmp_path: Path) -> None:
    stack = AskcosStack(tmp_path / "state", tmp_path / "askcos")
    stack.record(deployment("mongo"))
    again = stack.deployment()
    assert again is not None
    assert again.to_dict() == deployment("mongo").to_dict()
    assert json.loads((tmp_path / "askcos" / "stack.json").read_text())["commit"] == "c0ffee"


def test_the_record_is_on_the_volume_so_a_restore_moves_it(tmp_path: Path) -> None:
    """The deployment names launchers whose environments are on the volume, so
    it has to be *on* the volume: a checkpoint that rolls the environments
    back and leaves the record where it is restores one experiment's data
    under another experiment's processes. Run 34 did exactly that — it asked
    for mongo, the gateway and mcts, restored their volume, and started
    `fast_filter`, which was what the previous run had recorded.
    """
    state, askcos = tmp_path / "state", tmp_path / "askcos"
    stack = AskcosStack(state, askcos)
    stack.record(deployment("mongo", "gateway"))
    assert (askcos / "stack.json").exists()
    assert not (state / "stack.json").exists()
    # What a restore does, in the small: the volume goes back to a state that
    # knew nothing of this deployment, and the workload goes with it.
    (askcos / "stack.json").unlink()
    assert stack.deployment() is None
    assert stack.processes() == []


def test_an_unknown_commit_says_so(tmp_path: Path) -> None:
    # Better than a guess: an arm keyed on a commit must not be keyed on a lie.
    assert pushed_commit(tmp_path) == "unknown"
    (tmp_path / ".pushed-commit").write_text("abc123-dirty\n")
    assert pushed_commit(tmp_path) == "abc123-dirty"


def test_processes_do_not_inherit_a_working_directory(tmp_path):
    """A push replaces the checkout, so a supervisor that outlives one sits in
    a deleted directory; anything inheriting it cannot getcwd."""
    stack = AskcosStack(tmp_path / "state", tmp_path / "askcos")
    stack.record(Deployment(commit="c", specs=SPECS, launchers={n: "/nix/store/x" for n in SPECS}))
    assert all(p.working_dir and p.working_dir != "" for p in stack.processes())
    assert {p.working_dir for p in stack.processes()} == {str(Path.home())}


def test_repo_root_is_found_from_within_the_checkout(tmp_path, monkeypatch):
    """Not from __file__: installed by Nix this package lives in the store, and
    walking up from there reaches /nix/store, which a push would try to tar."""
    from askcos_verify import cli

    checkout = tmp_path / "askcos2_amnesic"
    (checkout / "nix" / "upstream").mkdir(parents=True)
    (checkout / "flake.nix").write_text("{ }")
    deep = checkout / "verify" / "askcos_verify"
    deep.mkdir(parents=True)

    monkeypatch.chdir(deep)
    assert cli._repo_root() == checkout.resolve()

    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match="no askcos2_amnesic checkout"):
        cli._repo_root()

    monkeypatch.setenv("ASKCOS_AMNESIC_REPO", str(tmp_path))
    with pytest.raises(ValueError, match="not an askcos2_amnesic checkout"):
        cli._repo_root()


def test_a_module_that_declares_readiness_gets_it(tmp_path):
    """A port probe passes while torchserve's worker is crash-looping, so the
    spec's own `ready` command must win when nix/upstream publishes one."""
    specs = {
        "template_relevance": dict(
            SPECS["template_relevance"], ready="curl -sf localhost/x | grep -q READY"
        ),
        "mongo": SPECS["mongo"],
    }
    stack = AskcosStack(tmp_path / "state", tmp_path / "askcos")
    stack.record(Deployment(commit="c", specs=specs, launchers={n: "/nix/store/x" for n in specs}))
    probes = {p.name: p.readiness_exec for p in stack.processes()}
    assert probes["template_relevance"] == "curl -sf localhost/x | grep -q READY"
    assert "/dev/tcp/127.0.0.1/27017" in probes["mongo"]


def test_processes_exempt_0_0_0_0_from_the_proxy(tmp_path, monkeypatch):
    """Upstream addresses its own modules as http://0.0.0.0:<port>. Left out
    of NO_PROXY, that internal hop goes to the fermenter's outbound proxy,
    which refuses it off-allowlist; the gateway reports only a JSON decode
    error, which looks like a broken module."""
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1,::1")
    stack = AskcosStack(tmp_path / "state", tmp_path / "askcos")
    stack.record(Deployment(commit="c", specs=SPECS, launchers={n: "/nix/store/x" for n in SPECS}))
    for p in stack.processes():
        assert "0.0.0.0" in p.env["NO_PROXY"].split(",")
        assert p.env["no_proxy"] == p.env["NO_PROXY"]


def test_the_stack_key_is_the_launchers_and_not_the_commit(monkeypatch, tmp_path):
    """What the key has to be: a name for the stack that would be built.

    The commit was the key until runs 20 and 21 each paid twenty minutes to
    re-seed Mongo for a change to a docstring and a lens. These are the three
    properties that makes that cost go away without letting two different
    stacks share a checkpoint.
    """
    drvs = {"gateway": "/nix/store/aaa.drv", "mongo": "/nix/store/bbb.drv"}
    monkeypatch.setattr(stack, "launcher_derivations", lambda repo, modules: drvs)
    key = stack.stack_key(tmp_path, ["mongo", "gateway"])
    # Same launchers, asked twice, in another order: the same stack.
    assert key == stack.stack_key(tmp_path, ["gateway", "mongo"])
    # A different expander is a different stack, because the search it drives
    # is a different search.
    assert stack.stack_key(tmp_path, ["mongo"], "http://127.0.0.1:9399/get_outcomes") != key
    assert len(key) == 16 and key.isalnum()


def test_a_rebuilt_module_gets_a_new_stack_key(monkeypatch, tmp_path):
    # The other half: a derivation path changes when the module's source, its
    # conda spec or the launcher script changes, so a stack that would come up
    # different never restores the old one's checkpoint.
    first = {"mongo": "/nix/store/aaa.drv"}
    monkeypatch.setattr(stack, "launcher_derivations", lambda repo, modules: first)
    before = stack.stack_key(tmp_path, ["mongo"])
    second = {"mongo": "/nix/store/ccc.drv"}
    monkeypatch.setattr(stack, "launcher_derivations", lambda repo, modules: second)
    assert stack.stack_key(tmp_path, ["mongo"]) != before
