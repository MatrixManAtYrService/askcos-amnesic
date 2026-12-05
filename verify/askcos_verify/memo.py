"""Keep what was expensive to compute, under a name that says what made it.

A stage on the fermenter is named by the commit it ran at, which is the safe
name and the costly one: a commit that changes how two answers are compared
makes upstream search every target again, five hours, to produce the bytes it
produced the day before. Run 63 found two faults one after the other and paid
that twice.

This keeps three things, each under the hash of everything that could change
it and nothing else:

- one target's sweep through upstream's planner in process: the launcher's
  derivation, the recorder script, the cases (which carry the whole world);
- the port's live search: the runner's derivation, the catalogue, the cases;
- one search through upstream's stack: the stack's key, the seed's key, the
  request.

A derivation path is the hash of everything that builds the thing
(`stack.launcher_derivations` has the argument), so a change to the port's
Rust moves the port's entries and leaves upstream's, and a change to a lens or
a test moves nothing. What is never kept is a judgement: comparing is cheap,
and it is the part being worked on.

**What this cannot see**, which is why it has an off switch. A key holds what
was thought of. Something that changes an answer without changing its key (a
service that is not deterministic, a file read from outside the derivation, a
fault in this module) is invisible from here, and a kept answer would go on
agreeing with itself. So: nothing that failed is kept, every report says how
much of it was recomputed (`tally`), and a run with `fresh` reads nothing,
computes everything and overwrites. The working rule is to iterate on kept
answers and to take the result from a fresh run.

Off until `configure` is called: the command line and the tests compute.
"""

from __future__ import annotations

import functools
import hashlib
import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

_root: Path | None = None
_fresh = False
_tally: dict[str, dict[str, int]] = {}


def configure(root: Path | None, *, fresh: bool = False) -> None:
    """Keep under `root`; with `fresh`, read nothing and overwrite. `None` is off."""
    global _root, _fresh  # noqa: PLW0603 (one switch, set once by an experiment)
    _root, _fresh = root, fresh
    _tally.clear()


def tally() -> dict[str, dict[str, int]]:
    """By kind: how many were kept from before and how many were computed."""
    return {kind: dict(counts) for kind, counts in sorted(_tally.items())}


def digest(*parts: str | bytes | Path) -> str:
    """One name for these parts, in order. A `Path` stands for its bytes."""
    hasher = hashlib.sha256()
    for part in parts:
        if isinstance(part, Path):
            inner = hashlib.sha256()
            with part.open("rb") as handle:
                for block in iter(lambda: handle.read(1 << 20), b""):
                    inner.update(block)
            body = inner.digest()
        else:
            body = part.encode() if isinstance(part, str) else part
        # Lengths, so that ("ab", "c") and ("a", "bc") are two names.
        hasher.update(len(body).to_bytes(8, "big"))
        hasher.update(body)
    return hasher.hexdigest()[:32]


@functools.cache
def producer(repo: Path, app: str) -> str:
    """The derivation of a `nix run` app: the hash of everything that builds it."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
    run = subprocess.run(  # noqa: S603
        ["nix", "eval", "--raw", f"path:{repo}#{app}.drvPath"],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
        cwd=repo,
        env=env,
    )
    if run.returncode != 0:
        raise RuntimeError(f"`nix eval .#{app}.drvPath` failed: {run.stderr[-800:]}")
    return run.stdout.strip()


def kept(kind: str, key: str, make: Callable[[Path], None]) -> Path:
    """The file or directory `make` writes, computed at most once per key.

    `make` is given a path that does not exist and must leave a file or a
    directory there. It is moved into place only when `make` returns, so an
    entry is whole or absent; one that raises leaves nothing.
    """
    if _root is None:
        raise RuntimeError("memo.kept called with the memo off; ask `on()` first")
    counts = _tally.setdefault(kind, {"kept": 0, "computed": 0})
    home = _root / kind
    home.mkdir(parents=True, exist_ok=True)
    final = home / key
    if final.exists() and not _fresh:
        counts["kept"] += 1
        return final
    making = home / f"{key}.making-{os.getpid()}"
    _remove(making)
    try:
        make(making)
        if not making.exists():
            raise RuntimeError(f"{kind}: nothing was written for {key}")
    except BaseException:
        _remove(making)
        raise
    _remove(final)
    making.rename(final)
    counts["computed"] += 1
    return final


def on() -> bool:
    return _root is not None


def _remove(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()
