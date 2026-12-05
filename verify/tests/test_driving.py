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


def _config(tmp_path, monkeypatch, outbound: list[str]) -> None:
    listed = ", ".join(f'"{h}"' for h in outbound)
    (tmp_path / "config.toml").write_text(f'[hosts.box]\nhost = "box"\noutbound = [{listed}]\n')
    monkeypatch.setenv("FERMENT_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))


def test_a_held_proxy_carries_the_list_in_the_config_not_the_one_it_started_with(
    monkeypatch, tmp_path, capsys
) -> None:
    from ferment import outbound

    monkeypatch.setattr(outbound, "REFRESH_EVERY", 0)
    _config(tmp_path, monkeypatch, ["cache.nixos.org"])
    proxy = cli._carrier("askcos", ["cache.nixos.org"])
    try:
        _config(tmp_path, monkeypatch, ["extensions.duckdb.org"])
        assert proxy._server.permits("extensions.duckdb.org", 443)
        assert not proxy._server.permits("cache.nixos.org", 443)
    finally:
        proxy.close()
    said = capsys.readouterr().err
    assert "now lists extensions.duckdb.org" in said
    assert "no longer lists cache.nixos.org" in said


def test_a_host_with_nowhere_to_go_gets_no_proxy() -> None:
    assert cli._carrier("askcos", []) is None


def test_a_second_attach_is_told_who_holds_the_first(monkeypatch, tmp_path, capsys) -> None:
    import os

    from ferment import attachments
    from typer.testing import CliRunner

    _config(tmp_path, monkeypatch, ["cache.nixos.org"])
    attachments.record("askcos", 43104, None)  # this process: alive, so it counts
    monkeypatch.setattr(cli.ssh, "hold_tunnel", lambda *a, **k: pytest.fail("held a second tunnel"))
    result = CliRunner().invoke(cli.app, ["attach", "askcos"])
    assert result.exit_code == 1
    assert f"already attached from this machine: pid {os.getpid()}" in result.output
    assert "carrying outbound connections" not in result.output


def test_an_attach_whose_tunnel_never_came_up_fails_and_leaves_no_record(
    monkeypatch, tmp_path
) -> None:
    from ferment import attachments
    from typer.testing import CliRunner

    _config(tmp_path, monkeypatch, [])
    monkeypatch.setattr(cli, "_target", lambda cfg, name: (object(), {}, "box"))
    seen = []
    monkeypatch.setattr(
        cli.ssh, "hold_tunnel", lambda *a, **k: seen.append(sorted(attachments.current())) or 255
    )
    result = CliRunner().invoke(cli.app, ["attach", "askcos"])
    assert seen == [["askcos"]]  # recorded while held
    assert result.exit_code == 255
    assert "lsof" in result.output
    assert attachments.current() == {}
