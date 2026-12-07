"""askcos-verify: stand the verification flow up on a machine, and take it down.

    askcos-verify fermenter create NAME --host my-host
    askcos-verify attach NAME                 # tunnel + outbound, hold it open
    askcos-verify stack up NAME               # build upstream's launchers, run them
    askcos-verify stack down NAME             # stop them; the volume stays
    askcos-verify experiment run NAME verify/experiments/templ_rel_matches.py
    askcos-verify experiment show NAME 3      # its claims, then its report
    askcos-verify board NAME                  # what's up, what's still starting
    askcos-verify gateway NAME /api/...       # one request, through the server
    askcos-verify fermenter rm NAME           # the VM, and everything on it

The VM gets no egress of its own, so anything that fetches — the first `stack
up`, which resolves six conda environments — has to run while `attach` holds
the proxy. Everything else works detached, experiments included: a run lives
in a systemd unit on the VM, so Ctrl-C here stops watching and nothing else,
and a run that does need to fetch waits for an attach instead of failing.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import shlex
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

import httpx
import typer
from ferment import attachments, config, identity, lifetime, outbound, ssh
from ferment.vm.base import ProviderError, VMSpec
from ferment.vm.lima import LimaProvider

from askcos_verify import datasets, settings, stack

app = typer.Typer(add_completion=False, help=__doc__, no_args_is_help=True)
fermenter_app = typer.Typer(no_args_is_help=True, help="Create, list and delete fermenters.")
stack_app = typer.Typer(
    no_args_is_help=True, help="Stand upstream's stack up on a fermenter, or stop it."
)
tab_app = typer.Typer(no_args_is_help=True, help="Run the candidate's page in a headless browser.")
experiment_app = typer.Typer(
    no_args_is_help=True,
    help="Run a verification experiment on a fermenter, and read what it found.",
)
data_app = typer.Typer(
    no_args_is_help=True,
    help="Upstream's seed data, on the drive that outlives every fermenter.",
)
app.add_typer(fermenter_app, name="fermenter")
app.add_typer(stack_app, name="stack")
app.add_typer(tab_app, name="tab")
app.add_typer(experiment_app, name="experiment")
app.add_typer(data_app, name="data")

# Experiments live here, beside the package that they import.
EXPERIMENTS = "verify/experiments"

# Settings a host entry carries that aren't the provider's own.
NOT_PROVIDER = {"provider", "outbound"}

# What marks a directory as this repo: the flake that builds upstream's
# launchers, and the directory those launchers are defined in.
REPO_MARKERS = ("flake.nix", "nix/upstream")


def _repo_root() -> Path:
    """The checkout to push.

    Deliberately *not* derived from `__file__`: installed by Nix, this package
    lives in the store, and walking up from there lands on /nix/store — which
    is a directory the push would happily tar. Found from the working
    directory instead, or named outright.
    """
    named = os.environ.get("ASKCOS_AMNESIC_REPO")
    candidates = [Path(named)] if named else [Path.cwd(), *Path.cwd().parents]
    for candidate in candidates:
        if all((candidate / marker).exists() for marker in REPO_MARKERS):
            return candidate.resolve()
    if named:
        raise ValueError(f"ASKCOS_AMNESIC_REPO={named} is not an askcos2_amnesic checkout")
    raise ValueError(
        f"no askcos2_amnesic checkout at or above {Path.cwd()} "
        "(looked for flake.nix and nix/upstream); cd to one, or set ASKCOS_AMNESIC_REPO"
    )


def log(msg: str) -> None:
    print(f"askcos-verify: {msg}", file=sys.stderr)


def emit(payload: object) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True, default=str))


def _fail(e: Exception) -> None:
    log(str(e))
    raise typer.Exit(1)


def _log_path(label: str) -> Path:
    """Where one remote command's output is kept, locally."""
    stamp = dt.datetime.now().strftime("%Y%m%dT%H%M%S")
    directory = Path(
        os.environ.get("ASKCOS_VERIFY_LOGS") or Path.home() / ".local/state/askcos-verify/logs"
    )
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f"{stamp}-{label}.log"


def _remote(
    target,
    command: str,
    *,
    label: str,
    forwards: list[ssh.Forward] | None = None,
) -> str:
    """Run one command on the fermenter, streaming its output and keeping all
    of it, and return what it printed.

    Every remote command goes through this, for two reasons that cost real
    time to learn:

    - **The whole output is kept.** A failure on the fermenter is often one
      line a long way up (a navigation race under a WASM compile, a git fetch
      under an evaluation trace), and piping the run through `tail` to keep it
      readable throws exactly that line away. The log file is named on
      failure, so the diagnosis is always still there.
    - **It cannot be detached.** This waits, which means a command's life is
      the ssh session's life, which is the proxy forward's life. A build sent
      off with `setsid` outlives the tunnel the VM reaches the network
      through, and then fails 74 seconds later as though the host were down.
    """
    path = _log_path(label)
    argv = [*ssh.argv(target, forwards), "--", command]
    out: list[str] = []
    with path.open("w") as handle:
        handle.write(f"$ {command}\n\n")
        proc = subprocess.Popen(
            argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            out.append(line)
            handle.write(line)
            handle.flush()
            sys.stderr.write(line)
        code = proc.wait()
    if code != 0:
        log(f"{label} failed (exit {code}); the whole log is at {path}")
        raise subprocess.CalledProcessError(code, argv, output="".join(out))
    return "".join(out)


def _fetch(target, path: str) -> str:
    """Read a file from the fermenter. Separate from `_remote` because this is
    data, not a command whose account of itself anyone wants: its bytes are
    the point, so they are neither streamed nor logged."""
    return ssh.run(target, f"cat {path}", capture=True).stdout


def _quietly(what: str, action: Callable[[], object]) -> None:
    """Do something after the result is in, and never let it change the result.

    Tearing down is not part of the answer. A headless run that had already
    written its 76 cases still exited non-zero because deleting a browser
    profile lost a race with the browser writing it, which is a tidiness
    problem reported as a failed check."""
    try:
        action()
    except Exception as e:  # noqa: BLE001 - deliberately: teardown cannot fail a run
        log(f"{what} did not finish cleanly ({e}); carrying on")


def _host(cfg: dict, name: str | None = None, *, host: str | None = None) -> tuple[str, dict]:
    """The host entry to use: `--host`, the one a known fermenter is on, or the
    only one there is."""
    hosts: dict[str, dict] = cfg.get("hosts") or {}
    if not hosts:
        raise ValueError(
            "no VM hosts configured: add a [hosts.NAME] table to "
            f"{config.config_path()} (docs/fermenter.md has one to copy)"
        )
    if host:
        if host not in hosts:
            raise ValueError(f"no host {host!r}; the config has {', '.join(sorted(hosts))}")
        return host, hosts[host]
    remembered = (cfg.get("fermenters") or {}).get(name or "")
    if remembered and remembered in hosts:
        return remembered, hosts[remembered]
    if len(hosts) == 1:
        only = next(iter(hosts))
        return only, hosts[only]
    raise ValueError(f"which host? --host one of {', '.join(sorted(hosts))}")


def _provider(spec: dict) -> LimaProvider:
    if spec.get("provider", "lima") != "lima":
        raise ValueError(f"provider {spec['provider']!r} isn't built; lima is")
    return LimaProvider(**{k: v for k, v in spec.items() if k not in NOT_PROVIDER})


def _client_key() -> str:
    """The public key the VM must authorize: ferment's own client key, made on
    first use, which is also the identity every `ssh_target` logs in with. A
    personal `~/.ssh` key would be authorized and then never offered."""
    return identity.client_key()[1]


def _local_commit(root: Path) -> str:
    """The commit being pushed, marked `-dirty` when the tree doesn't match it.
    A deployment built from uncommitted work should say so."""
    rev = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"], text=True, capture_output=True
    ).stdout.strip()
    if not rev:
        return "unknown"
    dirty = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain"], text=True, capture_output=True
    ).stdout.strip()
    return f"{rev}-dirty" if dirty else rev


def _git_through_proxy() -> str:
    """Teach the nix daemon's git about the proxy's CA.

    ferment's `install_script` writes both the shell env file and systemd's
    manager environment. The env file already names GIT_SSL_CAINFO and
    CURL_CA_BUNDLE, so a shell that sources it (`outbound.PRELUDE`) is fine;
    systemd's manager environment gets the shorter set, so a unit, or the nix
    daemon, inherits no name that git-over-curl honours. This closes that gap
    for the daemon's side of a fetch.

    Either way the failure is only "Failed to fetch git repository", naming
    neither a proxy nor a certificate: whichever process does the fetching, it
    needs both the proxy and the CA, and the message says nothing about which
    is missing. This repo meets it because `nix/chem` builds rdchiral_cpp from
    gitlab; the upstream module sources never showed it, because they arrive
    from the shared nix cache instead of being fetched.

    Idempotent, and the daemon is restarted only when this changed something,
    since restarting it mid-build would lose the build.
    """
    ca = "/etc/ferment/outbound-ca.pem"
    return (
        f'if [ -f {ca} ] && ! systemctl show-environment | grep -qxF "GIT_SSL_CAINFO={ca}"; then\n'
        f"  sudo systemctl set-environment GIT_SSL_CAINFO={ca} CURL_CA_BUNDLE={ca}\n"
        f"  sudo systemctl try-restart nix-daemon.service\n"
        f"fi"
    )


def _allow(cfg: dict, host: dict) -> list[str]:
    """Hosts the VM may reach through this machine. The VM host's list wins:
    it is that network that denies its VMs egress."""
    return list(host.get("outbound") or cfg["fermenter"].get("outbound") or [])


def _carrier(name: str, allow: list[str]) -> outbound.Proxy | None:
    """The proxy that carries `name`'s outbound connections, or None when its
    host lists nowhere to go.

    It keeps reading the list from the config for as long as it is held, and
    says so when the list changes. An attach is held for days, and one that
    enforced the list it started with refused a host added since with a 403
    that read exactly like a host never added."""
    if not allow:
        return None
    carrying = list(allow)

    def current() -> list[str]:
        nonlocal carrying
        cfg = settings.load_config()
        now = _allow(cfg, _host(cfg, name)[1])
        added = [h for h in now if h not in carrying]
        dropped = [h for h in carrying if h not in now]
        if added:
            log(f"outbound: the config now lists {', '.join(added)}; carrying it")
        if dropped:
            log(f"outbound: the config no longer lists {', '.join(dropped)}; refusing it")
        carrying = now
        return now

    return outbound.Proxy(allow, refresh=current)


def _remember(cfg: dict, name: str, host: str) -> None:
    cfg.setdefault("fermenters", {})[name] = host
    config.save(cfg)


def _target(cfg: dict, name: str, host: str | None = None):
    where, spec = _host(cfg, name, host=host)
    return _provider(spec).ssh_target(name), spec, where


def _push_and_start(target, name: str, allow: list[str], ferment_src: Path | None) -> None:
    """Push this checkout (and optionally a ferment checkout) and (re)start the
    VM's units. The VM reaches out through this machine while it runs."""
    root = _repo_root()
    commit = _local_commit(root)
    log(f"pushing {root} to {name} ({commit})...")
    ssh.push_dir(target, root, settings.VM_REPO)
    # The push carries no .git, so tell the VM what it just got: a deployment
    # records the commit, and an arm will be keyed on it.
    _remote(
        target,
        f"printf %s {shlex.quote(commit)} > {settings.vm(settings.VM_REPO)}/{stack.PUSHED_COMMIT}",
        label="record-commit",
    )
    if ferment_src is not None:
        if not (ferment_src / "pyproject.toml").exists():
            raise ValueError(f"{ferment_src} is not a ferment checkout")
        log(f"pushing ferment checkout {ferment_src} to {name}...")
        ssh.push_dir(target, ferment_src.resolve(), f"{settings.VM_SRC}/ferment")
    proxy = _carrier(name, allow)
    try:
        forwards = [proxy.forward()] if proxy else []
        if proxy:
            log(f"carrying {name}'s outbound connections, to: {', '.join(allow)}")
            _remote(target, outbound.install_script(), label="outbound-install")
            _remote(target, _git_through_proxy(), label="outbound-git")
        else:
            _remote(target, outbound.remove_script(), label="outbound-remove")
        log("building the VM's runtime and starting its units (first time: minutes)...")
        _remote(
            target,
            f"{outbound.PRELUDE}bash {settings.vm(settings.VM_VERIFY)}/vm/bootstrap.sh",
            label="bootstrap",
            forwards=forwards,
        )
    finally:
        if proxy:
            _report_refusals(proxy)


def _report_refusals(proxy) -> None:
    """Close the proxy and say what it turned away. Teardown, so it cannot
    fail whatever the command it was carrying already decided."""
    refused = proxy.seen.get("denied") or {}
    _quietly("closing the outbound proxy", proxy.close)
    if refused:
        log(f"outbound: refused {', '.join(refused)}; add what it needs to the host's `outbound`")


def _build_with_outbound(target, name: str, allow: list[str], command: str, *, label: str) -> str:
    """Run a command on the fermenter with this machine carrying its egress.

    Separate from `_push_and_start` because a build is not a deployment: the
    units are already running and must stay that way. What the two share is
    that the VM has no route of its own, so anything that fetches needs the
    proxy held open for as long as it runs — a detached build outlives the
    tunnel and then fails as though the host were down."""
    proxy = _carrier(name, allow)
    try:
        return _remote(
            target,
            f"{outbound.PRELUDE}{command}",
            label=label,
            forwards=[proxy.forward()] if proxy else [],
        )
    finally:
        if proxy:
            _report_refusals(proxy)


def _server(cfg: dict, name: str) -> str:
    """Where this machine reaches the fermenter's server: the attach's tunnel."""
    return f"http://127.0.0.1:{settings.CLIENT_PORT}"


def _ask(
    cfg: dict, name: str, method: str, path: str, body: object = None, timeout: float = 120.0
) -> Any:
    """One request to the fermenter's server, through the attach's tunnel.

    Returns `Any` rather than `object`: this is JSON off the wire, and the
    commands that read it say what they expect of it. Typing it as `object`
    only moves the work to an `assert isinstance(...)` at every call."""
    url = _server(cfg, name) + path
    try:
        r = httpx.request(method, url, json=body, timeout=timeout)
    except httpx.ConnectError as e:
        raise ValueError(
            f"nothing answering at {url}: is `askcos-verify attach {name}` running?"
        ) from e
    if r.status_code >= 400:
        raise ValueError(f"{method} {path}: {r.status_code} {r.text[:800]}")
    return r.json()


# -- fermenter ----------------------------------------------------------------


@fermenter_app.command("create")
def fermenter_create(
    name: Annotated[str, typer.Argument(help="Name for the new fermenter")],
    host: Annotated[str | None, typer.Option(help="Which [hosts.NAME] to put it on")] = None,
    ferment_src: Annotated[
        Path | None, typer.Option(help="A ferment checkout to push instead of the pin")
    ] = None,
) -> None:
    """Create the VM, push this checkout, and start the agent and the server."""
    cfg = settings.load_config()
    try:
        where, spec = _host(cfg, host=host)
        provider = _provider(spec)
        ttl = lifetime.parse_lifetime(cfg["fermenter"]["ttl"])
        vm = VMSpec(
            name=name,
            ttl=ttl,
            labels={"ferment-owner": settings.owner(), "ferment-kind": "askcos"},
            authorized_keys=[_client_key()],
            caches=list(cfg["fermenter"].get("caches", [])),
        )
        lives = f"delete after {ttl}" if ttl is not None else "no delete-me date"
        existing = next((v for v in provider.list() if v.name == name), None)
        if existing is None:
            log(f"creating a {provider.name} VM for {name} on {where} ({lives})...")
            provider.create(vm)
        else:
            # A create that got as far as the VM and then failed (a push, a
            # build) is resumed rather than refused: the VM holds nothing yet.
            log(f"{name} already exists on {where} ({existing.status}); carrying on with the rest")
        _remember(cfg, name, where)
        # Whatever made the VM, this client has to be let in with the identity
        # its ssh_target offers.
        provider.authorize_key(name, _client_key())
        target = provider.ssh_target(name)
        _push_and_start(target, name, _allow(cfg, spec), ferment_src)
    except (ProviderError, ValueError) as e:
        _fail(e)
    log(f"created {name}. Next: askcos-verify attach {name}")
    emit(provider.get(name).to_dict())


@fermenter_app.command("deploy")
def fermenter_deploy(
    name: Annotated[str, typer.Argument(help="Fermenter to update")],
    ferment_src: Annotated[
        Path | None, typer.Option(help="A ferment checkout to push instead of the pin")
    ] = None,
) -> None:
    """Push this checkout to a fermenter that exists and restart its units."""
    cfg = settings.load_config()
    try:
        target, spec, _ = _target(cfg, name)
        _push_and_start(target, name, _allow(cfg, spec), ferment_src)
    except (ProviderError, ValueError) as e:
        _fail(e)


@fermenter_app.command("ls")
def fermenter_ls() -> None:
    """Every fermenter on every configured host."""
    cfg = settings.load_config()
    out = []
    for where, spec in (cfg.get("hosts") or {}).items():
        try:
            out += [{**vm.to_dict(), "host": where} for vm in _provider(spec).list()]
        except (ProviderError, ValueError) as e:
            log(f"host {where}: {e}")
    emit(out)


@fermenter_app.command("rm")
def fermenter_rm(
    name: Annotated[str, typer.Argument(help="Fermenter to delete")],
    yes: Annotated[bool, typer.Option("--yes", help="Don't ask")] = False,
) -> None:
    """Delete the VM. Its checkpoints, conda environments and seeded Mongo go
    with it; what was kept on the shelf (blobs, archived checkpoints) stays."""
    cfg = settings.load_config()
    if not yes:
        typer.confirm(f"delete fermenter {name} and everything on its disk?", abort=True)
    try:
        target, spec, where = _target(cfg, name)
        _provider(spec).delete(name)
        (cfg.get("fermenters") or {}).pop(name, None)
        config.save(cfg)
    except (ProviderError, ValueError) as e:
        _fail(e)
    log(f"deleted {name} (on {where})")


@fermenter_app.command(
    "ssh", context_settings={"allow_extra_args": True, "ignore_unknown_options": True}
)
def fermenter_ssh(
    ctx: typer.Context, name: Annotated[str, typer.Argument(help="Fermenter")]
) -> None:
    """A shell on the VM, or a command on it: `fermenter ssh NAME -- journalctl -u askcos-server`."""
    cfg = settings.load_config()
    try:
        target, _, _ = _target(cfg, name)
    except (ProviderError, ValueError) as e:
        _fail(e)
    raise typer.Exit(subprocess.run([*target.argv(), *ctx.args]).returncode)


# -- attach -------------------------------------------------------------------


@app.command()
def attach(
    name: Annotated[str, typer.Argument(help="Fermenter to attach to")],
) -> None:
    """Hold the tunnel open: the server on a local port, and the VM's outbound
    connections carried through this machine. Ctrl-C detaches.

    One attach per fermenter from one machine, and it says who it is
    (ferment.attachments): a second one is told which process holds the first
    and since when, before it prints anything that reads as though it were
    the one carrying. The `outbound` list is re-read from the config while
    the attach is held, so editing it needs no restart."""
    cfg = settings.load_config()
    if (held := attachments.current().get(name)) is not None:
        _fail(ValueError(_already_attached(name, held)))
        return
    try:
        target, spec, where = _target(cfg, name)
    except (ProviderError, ValueError) as e:
        _fail(e)
        return
    allow = _allow(cfg, spec)
    proxy = _carrier(name, allow)
    forwards = [ssh.Forward(local=settings.CLIENT_PORT, remote=settings.VM_SERVER_PORT)]
    if proxy:
        forwards.append(proxy.forward())
    log(f"{name} (on {where}): server at {_server(cfg, name)}")
    if allow:
        log(f"carrying outbound connections to: {', '.join(allow)}")
    mine = attachments.record(name, settings.CLIENT_PORT, None)
    rc = 0
    try:
        rc = ssh.hold_tunnel(
            target, forwards, report=lambda what, state, msg: log(f"{what}: {state} {msg}".rstrip())
        )
    except KeyboardInterrupt:
        log("detached")
    finally:
        attachments.release(mine)
        if proxy:
            _report_refusals(proxy)
    if rc:
        # ssh has already said why, in its own words. The one worth translating
        # is a local port in use by something that left no record: an attach
        # from before attaches were recorded, or the ssh of one that was killed
        # outright (the tunnel runs in a session of its own and outlives that).
        log(
            f"the tunnel never came up (ssh exit {rc}); nothing is attached. If ssh said "
            f"'Address already in use', find what holds the port: lsof -nP -iTCP:{settings.CLIENT_PORT}"
        )
        raise typer.Exit(rc)


def _already_attached(name: str, held: attachments.Attachment) -> str:
    who = f"pid {held.pid}" if held.pid is not None else "another process"
    stop = f" (kill {held.pid})" if held.pid is not None else ""
    return (
        f"{name} is already attached from this machine: {who}, since {held.since}. "
        f"It is the one carrying; use it, or stop it{stop} and attach again"
    )


# -- the stack ----------------------------------------------------------------


@tab_app.command("digest")
def tab_digest(
    name: Annotated[str, typer.Argument(help="Fermenter")],
    out: Annotated[Path, typer.Option(help="Where to write the digest locally")] = Path(
        "tab-digest.json"
    ),
    port: Annotated[int, typer.Option(help="Port the page is served on, inside the VM")] = 8099,
) -> None:
    """Serve the page in the VM, drive it in headless chromium, bring the
    digest back.

    The Tab arm. Nothing leaves the VM while it runs and nothing needs to be
    attached: the page is a store path and the browser talks to 127.0.0.1, so
    this is the arm that can run while nobody is watching. The first build
    compiles RDKit to WASM on the fermenter, which is long; after that the
    store has it."""
    cfg = settings.load_config()
    try:
        target, spec, _ = _target(cfg, name)
        # This command `cd`s into the repo to reach the flake, so the digest's
        # path has to be anchored or the driver writes it into the checkout.
        remote = f"{settings.vm(settings.VM_STATE)}/tab-digest.json"
        in_repo = f"cd {settings.vm(settings.VM_REPO)} && "
        log(f"building the page and the driver on {name} (first time: a long compile)...")
        # The build has to carry the proxy, and the shell PRELUDE is how: a
        # `git+https` flake input (rdchiral_cpp) is fetched by the evaluating
        # nix process, which is this shell, not the daemon. systemd's manager
        # environment does not reach it, so without the PRELUDE git tries
        # gitlab.com directly and spends 74 seconds failing to connect.
        _build_with_outbound(
            target,
            name,
            _allow(cfg, spec),
            f"{in_repo}nix build --no-link --print-out-paths '.#browser-headless' > /dev/null",
            label="tab-build",
        )
        log("driving the page...")
        _remote(
            target,
            f"{in_repo}"
            f"$(nix build --no-link --print-out-paths '.#browser-headless')/bin/browser-headless "
            f"{remote} {port}",
            label="tab-drive",
        )
        got = _fetch(target, remote)
    except (ProviderError, ValueError, subprocess.CalledProcessError) as e:
        _fail(e)
    digest = json.loads(got)
    out.write_text(json.dumps(digest, indent=1) + "\n")
    log(
        f"{len(digest['cases'])} cases, RDKit {digest['rdkit_version']}, "
        f"ONNX Runtime Web {digest['ort_version']} -> {out}"
    )


@tab_app.command("pricer")
def tab_pricer(
    name: Annotated[str, typer.Argument(help="Fermenter")],
    out: Annotated[Path, typer.Option(help="Where to write the answers locally")] = Path(
        "tab-pricer.json"
    ),
    port: Annotated[int, typer.Option(help="Port the page is served on, inside the VM")] = 8098,
) -> None:
    """Serve the pricer page in the VM, drive it, bring its answers back.

    The pre-flight for `pricer_matches`' `tab` arm, over the page's own
    fixture: six rows, five molecules, no Mongo and no catalogue to build. It
    answers in seconds and it exercises everything the arm does that the arm's
    own code cannot be read for -- chromium on this machine, the engine in a
    worker, the parquet extension installed from the page's own origin.

    The real catalogue belongs to a run, not to a command: `experiment run`
    builds it from the seed and hands it to the page as an overlay.
    """
    cfg = settings.load_config()
    try:
        target, spec, _ = _target(cfg, name)
        remote = f"{settings.vm(settings.VM_STATE)}/tab-pricer.json"
        in_repo = f"cd {settings.vm(settings.VM_REPO)} && "
        log(f"building the pricer page and the driver on {name}...")
        _build_with_outbound(
            target,
            name,
            _allow(cfg, spec),
            f"{in_repo}nix build --no-link --print-out-paths '.#browser-pricer' > /dev/null",
            label="tab-pricer-build",
        )
        log("driving the page...")
        _remote(
            target,
            f"{in_repo}"
            f"$(nix build --no-link --print-out-paths '.#browser-pricer')/bin/browser-pricer "
            f"{remote} '' '' {port}",
            label="tab-pricer-drive",
        )
        got = _fetch(target, remote)
    except (ProviderError, ValueError, subprocess.CalledProcessError) as e:
        _fail(e)
    answered = json.loads(got)
    out.write_text(json.dumps(answered, indent=1) + "\n")
    log(
        f"{len(answered['answers'])} answers over {answered['catalogue_rows']} fixture rows, "
        f"DuckDB-WASM {answered['duckdb_version']} -> {out}"
    )


@stack_app.command("up")
def stack_up(
    name: Annotated[str, typer.Argument(help="Fermenter")],
    modules: Annotated[
        str | None,
        typer.Option(help="Comma-separated subset, e.g. mongo,gateway,template_relevance"),
    ] = None,
) -> None:
    """Build upstream's launchers from the pushed checkout and run them.

    The first time, each module resolves its conda environment (minutes,
    gigabytes), so run this attached. `board` shows the wait."""
    cfg = settings.load_config()
    wanted = [m.strip() for m in modules.split(",")] if modules else None
    try:
        emit(_ask(cfg, name, "POST", "/askcos/stack", {"modules": wanted}, timeout=3600))
    except ValueError as e:
        _fail(e)


@stack_app.command("down")
def stack_down(name: Annotated[str, typer.Argument(help="Fermenter")]) -> None:
    """Stop the stack. The volume stays, so the next `up` starts warm."""
    cfg = settings.load_config()
    try:
        emit(_ask(cfg, name, "DELETE", "/askcos/stack"))
    except ValueError as e:
        _fail(e)


@stack_app.command("show")
def stack_show(name: Annotated[str, typer.Argument(help="Fermenter")]) -> None:
    """What is deployed: the commit, and each launcher's store path."""
    cfg = settings.load_config()
    try:
        emit(_ask(cfg, name, "GET", "/askcos/stack"))
    except ValueError as e:
        _fail(e)


@app.command()
def board(name: Annotated[str, typer.Argument(help="Fermenter")]) -> None:
    """The board: the clock, the services, what's ready and what isn't."""
    cfg = settings.load_config()
    try:
        emit(_ask(cfg, name, "GET", "/board"))
    except ValueError as e:
        _fail(e)


@app.command()
def gateway(
    name: Annotated[str, typer.Argument(help="Fermenter")],
    path: Annotated[
        str, typer.Argument(help="A path on upstream's gateway, e.g. /api/legacy/celery/task")
    ],
    body: Annotated[
        str | None, typer.Option(help="JSON body; given, the request is a POST")
    ] = None,
) -> None:
    """One request to upstream's gateway, through the server's proxy."""
    cfg = settings.load_config()
    try:
        payload = json.loads(body) if body else None
        emit(_ask(cfg, name, "POST" if body else "GET", f"/gateway{path}", payload, timeout=600))
    except (ValueError, json.JSONDecodeError) as e:
        _fail(e)


@app.command()
def debug_recording(
    recording: Annotated[Path, typer.Argument(help="A debug recording saved from the amnesic view")],
    out: Annotated[Path, typer.Argument(help="A directory for callees, answers, searches and calls")],
) -> None:
    """A tab's debug recording, as the files the comparisons read."""
    from askcos_verify import debug

    try:
        emit(debug.write(debug.read(recording), out))
    except debug.Unreadable as e:
        _fail(e)


# -- experiments --------------------------------------------------------------


def _script(path: Path) -> tuple[str, str]:
    """An experiment script to submit: its module-style name and its text.

    The script is sent rather than read from the pushed checkout on purpose.
    A run then records exactly the text it ran, so a report can be read
    against the script that produced it even after the file has moved on —
    while what the script *imports* is the deployed revision, which the run's
    meta.json records separately.
    """
    found = path if path.exists() else _repo_root() / EXPERIMENTS / path.name
    if not found.exists():
        raise ValueError(f"no experiment script at {path} (nor in {EXPERIMENTS}/)")
    return found.name, found.read_text()


@experiment_app.command("run")
def experiment_run(
    name: Annotated[str, typer.Argument(help="Fermenter")],
    script: Annotated[Path, typer.Argument(help="Experiment script, e.g. templ_rel_matches.py")],
    param: Annotated[
        list[str] | None, typer.Option("--param", help="name=value, repeatable")
    ] = None,
    follow: Annotated[
        bool,
        typer.Option(
            "--follow/--no-follow",
            help="Print its log until it finishes (--no-follow: submit and return)",
        ),
    ] = True,
) -> None:
    """Submit an experiment and watch it.

    The run belongs to the fermenter, not to this terminal: it goes into a
    systemd unit of its own, so Ctrl-C here stops watching and nothing else.
    `experiment log` picks the watching back up."""
    cfg = settings.load_config()
    try:
        module, text = _script(script)
        started = _ask(
            cfg,
            name,
            "POST",
            "/experiments",
            {"name": module, "script": text, "who": settings.owner(), "params": list(param or [])},
        )
        log(f"experiment {started['id']} ({module}) submitted; {started['unit']} is running it")
        if follow:
            _follow(cfg, name, int(started["id"]))
    except (ProviderError, ValueError) as e:
        _fail(e)


def _follow(cfg: dict, name: str, exp_id: int) -> None:
    """Print a run's log as it is written, and its verdict when it ends.

    Ctrl-C detaches from the log; the run carries on. A run that is waiting on
    someone says so instead of looking hung, because that is a state the
    runner reports rather than a silence."""
    offset, said = 0, None
    try:
        while True:
            # The offset goes in the query string: the server reads it as one,
            # and a GET body would be ignored, which would reprint the whole
            # log every two seconds instead of only what is new.
            page = _ask(cfg, name, "GET", f"/experiments/{exp_id}/log?offset={offset}")
            if page["text"]:
                sys.stderr.write(page["text"])
            offset, state = page["offset"], page["state"]
            if state != said:
                log(f"experiment {exp_id}: {state}")
                said = state
            if state in ("succeeded", "failed", "died", "stopped"):
                break
            time.sleep(2)
    except KeyboardInterrupt:
        log(f"stopped watching; the run carries on (askcos-verify experiment log {name} {exp_id})")
        return
    experiment_show(name, exp_id)


@experiment_app.command("ls")
def experiment_ls(
    name: Annotated[str, typer.Argument(help="Fermenter")],
    limit: Annotated[int, typer.Option(help="How many of the newest to list")] = 20,
) -> None:
    """The runs on this fermenter, newest first."""
    cfg = settings.load_config()
    try:
        emit(_ask(cfg, name, "GET", f"/experiments?limit={limit}"))
    except ValueError as e:
        _fail(e)


@experiment_app.command("show")
def experiment_show(
    name: Annotated[str, typer.Argument(help="Fermenter")],
    exp_id: Annotated[int, typer.Argument(help="Which run")],
) -> None:
    """One run: its state, and its report once it has one."""
    cfg = settings.load_config()
    try:
        got = _ask(cfg, name, "GET", f"/experiments/{exp_id}")
    except ValueError as e:
        _fail(e)
        return
    report = got.get("report") or {}
    # The claims are the answer; the rest of the report is the evidence for
    # them, and printing all of it would bury them.
    for claim in report.get("claims") or []:
        log(claim)
    if report.get("verdict"):
        log(f"experiment {exp_id}: {report['verdict']}")
    emit(got)


@experiment_app.command("log")
def experiment_log(
    name: Annotated[str, typer.Argument(help="Fermenter")],
    exp_id: Annotated[int, typer.Argument(help="Which run")],
    follow: Annotated[
        bool, typer.Option("--follow", help="Keep printing until it finishes")
    ] = False,
) -> None:
    """What a run has printed."""
    cfg = settings.load_config()
    try:
        if follow:
            _follow(cfg, name, exp_id)
            return
        page = _ask(cfg, name, "GET", f"/experiments/{exp_id}/log")
        sys.stderr.write(page["text"])
        log(f"experiment {exp_id}: {page['state']}")
    except ValueError as e:
        _fail(e)


@experiment_app.command("stop")
def experiment_stop(
    name: Annotated[str, typer.Argument(help="Fermenter")],
    exp_id: Annotated[int, typer.Argument(help="Which run")],
) -> None:
    """Stop a run. Its checkpoints stay, so the next run reuses the stages that finished."""
    cfg = settings.load_config()
    try:
        emit(_ask(cfg, name, "POST", f"/experiments/{exp_id}/stop"))
    except ValueError as e:
        _fail(e)


@app.command()
def checkpoint(
    name: Annotated[str, typer.Argument(help="Fermenter")],
    message: Annotated[str, typer.Argument(help="What this state is")],
) -> None:
    """Snapshot the volume now: the environments, the working copies, Mongo's data."""
    cfg = settings.load_config()
    try:
        emit(
            _ask(
                cfg,
                name,
                "POST",
                "/checkpoints",
                {"message": message, "tags": ["by-hand"]},
                timeout=600,
            )
        )
    except ValueError as e:
        _fail(e)


@app.command()
def fuzz(
    planner: Annotated[str, typer.Argument(help="mcts or retro_star")] = "mcts",
    seeds: Annotated[str, typer.Option(help="Tables to generate, as FIRST:COUNT")] = "0:20",
    sweep_to: Annotated[
        int, typer.Option(help="The largest iteration budget; every smaller one is run too")
    ] = 80,
    jitters: Annotated[
        str,
        typer.Option(help="Score perturbations to run, comma-separated; the largest is the control"),
    ] = "1e-4,1e-2,0.2",
    measured: Annotated[
        float, typer.Option(help="The jitter whose verdict is reported: the ports' measured error")
    ] = 1e-4,
    jobs: Annotated[int, typer.Option(help="Upstream processes to run at once")] = 4,
    out: Annotated[Path, typer.Option(help="Where the report is written")] = Path("fuzz.json"),
    work: Annotated[
        Path | None,
        typer.Option(
            envvar="ASKCOS_VERIFY_WORK",
            help="Where requests and answers are kept: the bulk of a run, tens of "
            "megabytes a table while it is judged (default: beside --out)",
        ),
    ] = None,
) -> None:
    """Compare the port's search with upstream's over generated tables, on this machine.

    No fermenter and no stack: upstream's own planner runs in its own
    environment with its callees answering from a table
    (`nix/golden/search_in_process.py`), and the port replays every search it
    ran. Two verdicts come back — whether the two agree, and whether a
    perturbation of the ports' measured size ever changed a route — and each
    says `undecided` rather than `confirmed` when the run could not have
    shown otherwise. `askcos_verify.fuzz` has the reasoning.

    On a machine that is not x86_64-linux the planner's environment carries
    the substitutions `nix/upstream/modules.nix` records, so a run here is
    evidence about the search and not the reference; the same command on a
    fermenter is.
    """
    # Imported here: it pulls in the comparison, which the commands that only
    # talk to a fermenter have no use for.
    from askcos_verify import fuzz as fuzzing  # noqa: PLC0415

    try:
        first, count = (int(part) for part in seeds.split(":"))
        root = _repo_root()
        kept = (work or out.with_suffix(".work")).resolve()
        log(f"{count} table(s) from seed {first}, budgets up to {sweep_to}, {planner}...")
        report = fuzzing.measure(
            root,
            planner,
            list(range(first, first + count)),
            jitters=[float(j) for j in jitters.split(",") if j.strip()],
            measured=measured,
            sweep_to=sweep_to,
            work=kept,
            jobs=jobs,
        )
    except (ValueError, KeyError, fuzzing.Broken) as e:
        _fail(e)
    out.write_text(json.dumps(report, indent=1) + "\n")
    for name in ("agreement", "amplification"):
        log(f"{name}: {report[name]['verdict']} — {report[name]['why']}")
    log(f"{report['upstream_searches']} upstream searches -> {out}")
    if "refuted" in (report["agreement"]["verdict"], report["amplification"]["verdict"]):
        raise typer.Exit(1)


@app.command()
def crossed(
    planner: Annotated[str, typer.Argument(help="mcts or retro_star")] = "mcts",
    catalogue: Annotated[
        Path, typer.Option(help="The buyables as the page reads them: the slim Parquet")
    ] = Path("buyables-slim.parquet"),
    targets: Annotated[
        Path, typer.Option(help="Molecules to search for, one SMILES a line")
    ] = Path("corpus/crossed.txt"),
    budget: Annotated[
        int, typer.Option(help="The largest iteration budget; every smaller one is run too")
    ] = 30,
    jitters: Annotated[
        str,
        typer.Option(
            help="Score perturbations to run, comma-separated; the largest is the control, "
            "and 0 reverses exact ties instead of moving a score"
        ),
    ] = "0,1e-4,1e-2,0.2",
    measured: Annotated[
        float, typer.Option(help="The jitter whose verdict is reported: the ports' measured error")
    ] = 1e-4,
    jobs: Annotated[int, typer.Option(help="Upstream processes to run at once")] = 4,
    out: Annotated[Path, typer.Option(help="Where the report is written")] = Path("crossed.json"),
    work: Annotated[
        Path | None,
        typer.Option(envvar="ASKCOS_VERIFY_WORK", help="Where requests and answers are kept"),
    ] = None,
) -> None:
    """Run upstream's planner over the port's own live expansions, on this machine.

    The port searches live — its own chemistry, template model, filter and
    catalogue — and what its callees said becomes the world upstream's planner
    searches, in its own environment. The expansions are the same bytes on
    both sides, so a difference is the planner's; and the scores are a real
    model's, which is the question `fuzz` could not ask of a generated table.
    `askcos_verify.crossed` has the reasoning.
    """
    from askcos_verify import crossed as crossing  # noqa: PLC0415
    from askcos_verify import fuzz as fuzzing  # noqa: PLC0415

    try:
        root = _repo_root()
        listed = targets if targets.is_absolute() else root / targets
        molecules = [
            line.strip()
            for line in listed.read_text().splitlines()
            if line.strip() and not line.startswith("#")
        ]
        kept = (work or out.with_suffix(".work")).resolve()
        log(f"{len(molecules)} target(s), budgets up to {budget}, {planner}, live...")
        report = crossing.measure(
            root,
            planner,
            molecules,
            budget=budget,
            jitters=[float(j) for j in jitters.split(",") if j.strip()],
            measured=measured,
            catalogue=catalogue.resolve(),
            work=kept,
            jobs=jobs,
        )
    except (ValueError, KeyError, OSError, fuzzing.Broken) as e:
        _fail(e)
    out.write_text(json.dumps(report, indent=1) + "\n")
    for name in ("agreement", "amplification"):
        log(f"{name}: {report[name]['verdict']} — {report[name]['why']}")
    log(f"covering: {report['covering']['rounds']}")
    log(f"{report['upstream_searches']} upstream searches -> {out}")
    if "refuted" in (report["agreement"]["verdict"], report["amplification"]["verdict"]):
        raise typer.Exit(1)


def main() -> None:
    app()


# -- data ---------------------------------------------------------------------
#
# Fermenters are disposable; this data is not. It is fetched once to a drive
# attached to *this* machine and copied into whichever fermenter needs it, so
# that deleting a VM costs minutes rather than another download
# (`askcos_verify.datasets`).


@data_app.command("ls")
def data_ls(
    stash: Annotated[str | None, typer.Option(help="Where the stash is; $ASKCOS_STASH otherwise")] = None,
    profile: Annotated[str | None, typer.Option(help="Only this profile's datasets")] = None,
    verify_digests: Annotated[bool, typer.Option("--verify", help="Re-read each file and check its sha256")] = False,
) -> None:
    """What upstream publishes, what the stash holds of it, and under what terms."""
    try:
        store = datasets.Stash.find(stash)
        wanted = datasets.wanted(None, profile) if profile else list(datasets.MANIFEST)
    except datasets.StashError as e:
        _fail(e)
    rows = []
    for d in wanted:
        entry = store.entry(d.name)
        row = {
            "name": d.name,
            "tier": d.tier,
            "megabytes": d.megabytes,
            "collection": d.collection,
            "stashed": entry is not None,
        }
        if entry is not None:
            row["sha256"] = entry.sha256[:16]
            row["fetched"] = entry.fetched
            if verify_digests:
                row["intact"] = store.verify(d.name)
        if d.note:
            row["note"] = d.note
        rows.append(row)
    emit({
        "stash": str(store.root),
        "attached": store.root.exists() or store.root.parent.is_dir(),
        "tiers": datasets.TIERS,
        "profiles": {k: len(v) for k, v in datasets.PROFILES.items()},
        "megabytes_stashed": round(sum(e.bytes for e in store.entries()) / 1e6, 1),
        "datasets": rows,
    })  # fmt: skip


@data_app.command("fetch")
def data_fetch(
    names: Annotated[list[str] | None, typer.Argument(help="Datasets; omitted, --profile decides")] = None,
    profile: Annotated[str, typer.Option(help="bkms (default), open, or all")] = "bkms",
    stash: Annotated[str | None, typer.Option(help="Where the stash is; $ASKCOS_STASH otherwise")] = None,
    again: Annotated[bool, typer.Option("--again", help="Fetch even what is already there")] = False,
) -> None:
    """Download upstream's seed data to the stash, skipping what is already in it.

    Nothing here touches a fermenter: the download runs on this machine, which
    is the one holding the durable disk. A fermenter is seeded from the stash
    afterwards, so a blank one costs a copy instead of a download.
    """
    try:
        store = datasets.Stash.find(stash)
        chosen = datasets.wanted(names, profile)
    except datasets.StashError as e:
        _fail(e)
    log(f"stash: {store.root}")
    got, failed = [], []
    for d in chosen:
        if not again and store.verify(d.name):
            log(f"have {d.name} ({d.megabytes} MB)")
            entry = store.entry(d.name)
            assert entry is not None
            got.append(entry)
            continue
        log(f"fetching {d.name} ({d.megabytes} MB, {d.tier})")
        try:
            got.append(store.fetch(d, again=again))
        except datasets.StashError as e:
            log(str(e))
            failed.append(d.name)
    emit({
        "stash": str(store.root),
        "fetched": [{"name": e.name, "megabytes": e.megabytes, "sha256": e.sha256} for e in got],
        "failed": failed,
        "megabytes": round(sum(e.bytes for e in got) / 1e6, 1),
    })  # fmt: skip
    if failed:
        raise typer.Exit(1)


@data_app.command("push")
def data_push(
    name: Annotated[str, typer.Argument(help="Fermenter")],
    datasets_: Annotated[list[str] | None, typer.Argument(help="Datasets; omitted, --profile decides")] = None,
    profile: Annotated[str, typer.Option(help="bkms (default), open, or all")] = "bkms",
    stash: Annotated[str | None, typer.Option(help="Where the stash is; $ASKCOS_STASH otherwise")] = None,
    again: Annotated[bool, typer.Option("--again", help="Send even what the fermenter already holds")] = False,
) -> None:
    """Copy seed data from the drive into a fermenter, verifying what arrives.

    This is the step that makes a fermenter disposable: the download happened
    once, on this machine, and a blank fermenter costs this copy instead. The
    server computes the digest of what it received and this compares it with
    the one on the drive, so an upload that lost bytes is an error rather than
    a fermenter holding half a catalog.
    """
    cfg = settings.load_config()
    try:
        store = datasets.Stash.find(stash)
        chosen = datasets.wanted(datasets_, profile)
        held = {f["name"]: f for f in (_ask(cfg, name, "GET", "/askcos/data")or {}).get("files", [])}
    except (datasets.StashError, ValueError) as e:
        _fail(e)
    sent, skipped, failed = [], [], []
    for d in chosen:
        entry = store.entry(d.name)
        if entry is None:
            log(f"not on the drive: {d.name} (run `data fetch` first)")
            failed.append(d.name)
            continue
        there = held.get(d.name)
        if not again and there and there["sha256"] == entry.sha256:
            log(f"already there: {d.name} ({entry.megabytes} MB)")
            skipped.append(d.name)
            continue
        log(f"sending {d.name} ({entry.megabytes} MB)")
        try:
            arrived = _put_file(cfg, name, d.name, store.path_for(d.name))
        except ValueError as e:
            log(str(e))
            failed.append(d.name)
            continue
        if arrived.get("sha256") != entry.sha256:
            log(
                f"what arrived is not what was sent: {d.name} "
                f"(drive {entry.sha256[:16]}, fermenter {str(arrived.get('sha256'))[:16]})"
            )
            failed.append(d.name)
            continue
        sent.append({"name": d.name, "megabytes": entry.megabytes, "path": arrived.get("path")})
    emit({"fermenter": name, "sent": sent, "already_there": skipped, "failed": failed})
    if failed:
        raise typer.Exit(1)


def _put_file(cfg: dict, name: str, key: str, path: Path, timeout: float = 3600.0) -> Any:
    """Stream one file to the fermenter's server.

    `httpx` takes a file object as the body and reads it in chunks, so neither
    end holds a 405 MB file in memory.
    """
    url = _server(cfg, name) + f"/askcos/data/{key}"
    try:
        with path.open("rb") as f:
            r = httpx.put(url, content=f, timeout=timeout, headers={"Content-Type": "application/gzip"})
    except httpx.ConnectError as e:
        raise ValueError(f"nothing answering at {url}: is `askcos-verify attach {name}` running?") from e
    if r.status_code >= 400:
        raise ValueError(f"PUT {key}: {r.status_code} {r.text[:400]}")
    return r.json()


if __name__ == "__main__":
    main()
