"""The scaffolding around a remote command, checked without a fermenter.

Every test here stands for a failure that cost real time on the box, and none
of them was in the thing being verified: a digest written into the checkout
because a path was relative, an error thrown away because the run was piped
through `tail`, a build detached from the tunnel it reached the network
through, and a finished run failed by its own tidying-up. They are cheap to
state and they were expensive to learn.
"""

from __future__ import annotations

import subprocess

import pytest

from askcos_verify import cli, settings


def test_a_vm_path_in_a_command_is_anchored_to_the_home_directory() -> None:
    # The constants are relative, so a command that `cd`s first would resolve
    # them against wherever it landed.
    assert settings.vm(settings.VM_STATE) == '"$HOME"/ferment/state'
    assert settings.vm(settings.VM_REPO).startswith('"$HOME"/')


def test_the_digest_path_is_not_relative() -> None:
    # The driver is handed this path after the command has already `cd`'d into
    # the repo: relative would put the digest inside the checkout.
    source = (cli.__file__ and open(cli.__file__).read()) or ""
    assert 'f"{settings.vm(settings.VM_STATE)}/tab-digest.json"' in source


class FakeTarget:
    def argv(self) -> list[str]:
        return ["/bin/sh", "-c"]


def _run(monkeypatch, tmp_path, script: str, **kwargs) -> str:
    """Run `_remote` against a local shell instead of a fermenter. `_remote`
    appends `--` and the command, exactly as it does to an ssh argv, and
    `sh -c -- <script>` runs the script: the only thing standing in is where
    the shell is."""
    monkeypatch.setenv("ASKCOS_VERIFY_LOGS", str(tmp_path))
    monkeypatch.setattr(cli.ssh, "argv", lambda target, forwards=None: target.argv())
    return cli._remote(FakeTarget(), script, label="test", **kwargs)


def test_a_remote_command_keeps_all_of_its_output(monkeypatch, tmp_path) -> None:
    # The line that explains a failure is often a long way from the end, which
    # is why nothing may be piped through `tail`.
    script = "echo 'the line that matters'; echo noise"
    out = _run(monkeypatch, tmp_path, script)
    assert "the line that matters" in out
    logs = list(tmp_path.glob("*-test.log"))
    assert len(logs) == 1
    kept = logs[0].read_text()
    assert "the line that matters" in kept and "noise" in kept


def test_a_failure_names_the_log_and_keeps_what_came_before_it(
    monkeypatch, tmp_path, capsys
) -> None:
    script = "echo 'the real error'; exit 3"
    with pytest.raises(subprocess.CalledProcessError) as caught:
        _run(monkeypatch, tmp_path, script)
    assert caught.value.returncode == 3
    assert "the real error" in caught.value.output
    said = capsys.readouterr().err
    log = next(iter(tmp_path.glob("*-test.log")))
    assert str(log) in said  # so the diagnosis is findable after the fact
    assert "the real error" in log.read_text()


def test_a_remote_command_is_waited_for(monkeypatch, tmp_path) -> None:
    # A command that outlives the ssh session outlives the proxy forward the
    # VM reaches the network through, so `_remote` must not return early.
    script = "sleep 0.3; echo finished"
    assert "finished" in _run(monkeypatch, tmp_path, script)


def test_teardown_cannot_fail_a_finished_run(capsys) -> None:
    def explode() -> None:
        raise OSError("ENOTEMPTY: the browser was still writing its profile")

    cli._quietly("deleting the profile", explode)  # does not raise
    assert "did not finish cleanly" in capsys.readouterr().err


def test_closing_the_proxy_reports_refusals_and_still_closes(capsys) -> None:
    class Proxy:
        seen = {"denied": {"gitlab.com": 1}}
        closed = False

        def close(self) -> None:
            type(self).closed = True
            raise OSError("the tunnel went first")

    cli._report_refusals(Proxy())
    said = capsys.readouterr().err
    assert Proxy.closed
    assert "gitlab.com" in said  # what to add to the host's allowlist
    assert "did not finish cleanly" in said
