"""askcos-verify: stand the verification flow up on a machine, and take it down.

    askcos-verify fermenter create NAME --host amd64-askcos
    askcos-verify attach NAME                 # tunnel + outbound, hold it open
    askcos-verify stack up NAME               # build upstream's launchers, run them
    askcos-verify stack down NAME             # stop them; the volume stays
    askcos-verify board NAME                  # what's up, what's still starting
    askcos-verify gateway NAME /api/...       # one request, through the server
    askcos-verify fermenter rm NAME           # the VM, and everything on it

The VM gets no egress of its own, so anything that fetches — the first `stack
up`, which resolves six conda environments — has to run while `attach` holds
the proxy. Everything else works detached.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Annotated

import httpx
import typer
from ferment import config, identity, lifetime, outbound, ssh
from ferment.vm.base import ProviderError, VMSpec
from ferment.vm.lima import LimaProvider

from askcos_verify import settings, stack

app = typer.Typer(add_completion=False, help=__doc__, no_args_is_help=True)
fermenter_app = typer.Typer(no_args_is_help=True, help="Create, list and delete fermenters.")
stack_app = typer.Typer(
    no_args_is_help=True, help="Stand upstream's stack up on a fermenter, or stop it."
)
tab_app = typer.Typer(no_args_is_help=True, help="Run the candidate's page in a headless browser.")
app.add_typer(fermenter_app, name="fermenter")
app.add_typer(stack_app, name="stack")
app.add_typer(tab_app, name="tab")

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


def _host(cfg: dict, name: str | None = None, *, host: str | None = None) -> tuple[str, dict]:
    """The host entry to use: `--host`, the one a known fermenter is on, or the
    only one there is."""
    hosts: dict[str, dict] = cfg.get("hosts") or {}
    if not hosts:
        raise ValueError(
            "no VM hosts configured: add a [hosts.NAME] table to "
            f"{config.config_path()} (../FERMENT.md has one to copy)"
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

    ferment's `install_script` puts http_proxy, SSL_CERT_FILE, NIX_SSL_CERT_FILE
    and REQUESTS_CA_BUNDLE into systemd's environment and restarts the daemon,
    which covers nix's own fetching and anything using python or openssl. It
    does not set GIT_SSL_CAINFO or CURL_CA_BUNDLE, and a `git+https` flake
    input is fetched by the daemon shelling out to git, which uses curl, which
    honours neither of the names that are set. The failure is just "Failed to
    fetch git repository", with no mention of a proxy or a certificate.

    This repo meets it because `nix/chem` builds rdchiral_cpp from gitlab; the
    upstream module sources never showed it, because they arrive from the
    shared nix cache instead of being fetched. Idempotent, and the daemon is
    restarted only when this changed something, since restarting it mid-build
    would lose the build.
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
    ssh.run(target, f"printf %s {shlex.quote(commit)} > {settings.VM_REPO}/{stack.PUSHED_COMMIT}")
    if ferment_src is not None:
        if not (ferment_src / "pyproject.toml").exists():
            raise ValueError(f"{ferment_src} is not a ferment checkout")
        log(f"pushing ferment checkout {ferment_src} to {name}...")
        ssh.push_dir(target, ferment_src.resolve(), f"{settings.VM_SRC}/ferment")
    proxy = outbound.Proxy(allow) if allow else None
    try:
        forwards = [proxy.forward()] if proxy else []
        if proxy:
            log(f"carrying {name}'s outbound connections, to: {', '.join(allow)}")
            ssh.run(target, outbound.install_script())
            ssh.run(target, _git_through_proxy())
        else:
            ssh.run(target, outbound.remove_script())
        log("building the VM's runtime and starting its units (first time: minutes)...")
        ssh.run(
            target,
            f"{outbound.PRELUDE}bash {settings.VM_VERIFY}/vm/bootstrap.sh",
            forwards=forwards,
        )
    finally:
        if proxy:
            refused = proxy.seen.get("denied") or {}
            proxy.close()
            if refused:
                log(
                    f"outbound: refused {', '.join(refused)}; add what it needs to the host's `outbound`"
                )


def _server(cfg: dict, name: str) -> str:
    """Where this machine reaches the fermenter's server: the attach's tunnel."""
    return f"http://127.0.0.1:{settings.CLIENT_PORT}"


def _ask(
    cfg: dict, name: str, method: str, path: str, body: object = None, timeout: float = 120.0
) -> object:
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
    connections carried through this machine. Ctrl-C detaches."""
    cfg = settings.load_config()
    try:
        target, spec, where = _target(cfg, name)
    except (ProviderError, ValueError) as e:
        _fail(e)
        return
    allow = _allow(cfg, spec)
    proxy = outbound.Proxy(allow) if allow else None
    forwards = [ssh.Forward(local=settings.CLIENT_PORT, remote=settings.VM_SERVER_PORT)]
    if proxy:
        forwards.append(proxy.forward())
    log(f"{name} (on {where}): server at {_server(cfg, name)}")
    if allow:
        log(f"carrying outbound connections to: {', '.join(allow)}")
    try:
        ssh.hold_tunnel(
            target, forwards, report=lambda what, state, msg: log(f"{what}: {state} {msg}".rstrip())
        )
    except KeyboardInterrupt:
        log("detached")
    finally:
        if proxy:
            refused = proxy.seen.get("denied") or {}
            proxy.close()
            if refused:
                log(
                    f"outbound: refused {', '.join(refused)}; add what it needs to the host's `outbound`"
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
        target, _, _ = _target(cfg, name)
        remote = f"{settings.VM_STATE}/tab-digest.json"
        log(f"building the page and the driver on {name} (first time: a long compile)...")
        ssh.run(
            target,
            f"cd {settings.VM_REPO} && "
            f"nix build --no-link --print-out-paths '.#browser-headless' > /dev/null",
        )
        log("driving the page...")
        ssh.run(
            target,
            f"cd {settings.VM_REPO} && "
            f"$(nix build --no-link --print-out-paths '.#browser-headless')/bin/browser-headless "
            f"{shlex.quote(remote)} {port}",
        )
        got = ssh.run(target, f"cat {shlex.quote(remote)}", capture=True).stdout
    except (ProviderError, ValueError, subprocess.CalledProcessError) as e:
        _fail(e)
    digest = json.loads(got)
    out.write_text(json.dumps(digest, indent=1) + "\n")
    log(
        f"{len(digest['cases'])} cases, RDKit {digest['rdkit_version']}, "
        f"ONNX Runtime Web {digest['ort_version']} -> {out}"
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


def main() -> None:
    app()


if __name__ == "__main__":
    main()
