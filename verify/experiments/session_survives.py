"""Does a saved session show its result again in a fresh browser, with no model?

Stage 5 of PLAN.md's assembly. The page is amnesic: a reload forgets every
search. What it remembers is what its one user saves, as one file. This
checks that the file is enough.

Two browsers, the second started from nothing after the first is gone:

**The first** opens the shell, searches from upstream's Tree Builder in the
askcos view, opens the result in the Tree Explorer, and saves the session as
the amnesic view's Save button does.

**The second** opens the shell, loads that file as the Load button does, and
opens the same result in the Tree Explorer.

Two claims:

- *The file is the session.* The second browser shows the result the first
  showed: the same trees, chemicals and reactions on the screen, structures
  drawn, and the same digest over what the store holds.
- *Showing it takes no model.* The second browser never loads the runtime's
  live part: the template model, the filter and the planners' chemistry are
  not fetched. It replays the recording.

Upstream's stack is not asked anything.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

from ferment.flow import FlowExperiment, experiment, note, stage

from askcos_verify import datasets, stack
from askcos_verify.stages import (
    REPO,
    STATE,
    Broken,
    Deployed,
    arch,
    buyables_files,
    catalogue,
    present,
    run_fetching,
    seed_key,
    seeded,
    upstream_up,
)


@dataclasses.dataclass
class Params:
    """What the run was submitted with (`--param name=value`)."""

    #: The molecule typed into the Tree Builder.
    target: str = "CCOC(=O)CC(C)=O"
    # Upstream's stack is not asked anything here. It is brought up because
    # the catalogue is built from the seed, and the seed is a stage on a stack.
    modules: str = "mongo,gateway,template_relevance,fast_filter,scscore,expand_one,mcts"
    profile: str = "bkms"
    #: How long each driver waits for its page.
    minutes: int = 120


def _work(kind: str, commit: str) -> Path:
    out = STATE / "recordings" / f"session-{arch()}-{kind}-{commit[:12]}"
    out.mkdir(parents=True, exist_ok=True)
    return out


def _notes(said: str | None) -> None:
    for line in (said or "").splitlines():
        if "page: booted" in line or "page threw" in line or "server: 404" in line:
            note(tab=line.split("headless:", 1)[-1].strip()[:400])


@stage("session-warmed-{commit}", uses_stack=False, reads=True)
def warmed(commit: str) -> str:
    """Build what the later stages run, while a fetch can wait for an attach."""
    run_fetching(
        "nix build --no-link .#browser-session",
        what="building upstream's frontend, the site, the shell and its driver",
    )
    return commit


@stage("session-saved-{commit}-{key}", uses_stack=False, reads=True)
def saved(warm: str, commit: str, key: str, target: str, parquet: str, minutes: int) -> str:
    """Search and save in one browser; the path of what the page said.

    The session is written beside it, as `<path>.session.json`.
    """
    work = _work("save", commit)
    asked = work / "target.txt"
    asked.write_text(target + "\n")
    out = work / "answers.json"
    for old in (out, Path(f"{out}.session.json")):
        old.unlink(missing_ok=True)
    said = run_fetching(
        f"nix run .#browser-session -- save {out} {parquet} {asked} 8095 {minutes}",
        what="searching in the shell and saving the session",
    )
    _notes(said)
    if not out.exists() or not Path(f"{out}.session.json").exists():
        raise Broken(f"the page left no session at {out}: see the driver's output above")
    return str(out)


@stage("session-loaded-{commit}-{key}", uses_stack=False, reads=True)
def loaded(warm: str, commit: str, key: str, first: str, parquet: str, minutes: int) -> str:
    """Load the session in a browser started from nothing; what that page said."""
    work = _work("load", commit)
    out = work / "answers.json"
    out.unlink(missing_ok=True)
    said = run_fetching(
        f"nix run .#browser-session -- load {out} {first}.session.json {parquet} 8095 {minutes}",
        what="loading the session in a fresh browser",
    )
    _notes(said)
    if not out.exists():
        raise Broken(f"the page left no answers at {out}: see the driver's output above")
    return str(out)


@experiment()
def session_survives(x: FlowExperiment, p: Params) -> dict[str, object]:
    """Save a session in one browser, load it in another, compare what is shown."""
    commit = stack.pushed_commit(REPO)
    modules = tuple(m.strip() for m in p.modules.split(",") if m.strip())
    x.note(commit=commit, target=p.target, arch=arch())

    stack_name = stack.stack_key(REPO, list(modules))
    deployed: Deployed = upstream_up(stack_name, modules)
    found = present([d.name for d in datasets.wanted(None, p.profile)])
    key = seed_key(found)
    ready = seeded(deployed, key, p.profile, tuple(found))
    parquet = catalogue(ready, key, buyables_files(found))

    warm = warmed(commit)
    first_path = saved(warm, commit, key, p.target, parquet, p.minutes)
    second_path = loaded(warm, commit, key, first_path, parquet, p.minutes)
    first = json.loads(Path(first_path).read_text())
    second = json.loads(Path(second_path).read_text())
    made, again = first["searches"][0], second["searches"][0]

    # -- the file is the session ------------------------------------------------------
    if made["result_state"] != "completed" or not made["shown"]:
        same, same_why = (
            "undecided",
            f"the first browser had no finished result to save ({made['result_state']})",
        )
    elif second["rows_before_the_load"]:
        same = "undecided"
        same_why = f"the second browser was not empty: {second['rows_before_the_load']}"
    elif again["shown"] != made["shown"]:
        same = "refuted"
        same_why = f"saved as {made['shown']!r} and shown after loading as {again['shown']!r}"
    elif again["result_id"] != made["result_id"] or again["trees"] != made["trees"]:
        same = "refuted"
        same_why = "the loaded result is not the one that was saved"
    elif second["digest"] != first["digest"]:
        same = "refuted"
        same_why = (
            f"the store held {first['digest'][:12]} when saved and {second['digest'][:12]} "
            "after loading"
        )
    elif not again["drawn"]:
        same, same_why = "refuted", "the loaded result was shown with no structure drawn"
    else:
        same = "confirmed"
        same_why = (
            f"{again['shown']}, in both; {again['drawn']} structure(s) drawn after loading; "
            f"digest {second['digest'][:12]} in both"
        )
    x.note(session_file=f"{same}: {same_why}")

    # -- showing it takes no model ----------------------------------------------------
    parts = second["loaded"]
    if not again["shown"]:
        light, light_why = "undecided", "nothing was shown after loading"
    elif "live" in parts:
        light = "refuted"
        light_why = f"the second browser loaded the live part: {', '.join(parts)}"
    else:
        light = "confirmed"
        light_why = (
            f"the second browser loaded {', '.join(parts)} and not the live part; "
            f"{again['ms'] / 1000:.1f} s from the file to the result on the screen, "
            f"where the search took {made['ms'] / 1000:.0f} s"
        )
    x.note(no_model=f"{light}: {light_why}")

    x.note(
        first_loaded=", ".join(first["loaded"]),
        first_boot=json.dumps(first["boot"]),
        second_boot=json.dumps(second["boot"]),
        session_megabytes=f"{first['session_bytes'] / 1e6:.1f}",
        refused_in_first=len(first["refused"]),
        refused_in_second=len(second["refused"]),
    )
    for line in sorted(set(first["refused"] + second["refused"])):
        x.note(refused=line[:300])

    verdicts = [same, light]
    verdict = (
        "refuted"
        if "refuted" in verdicts
        else "undecided"
        if "undecided" in verdicts
        else "confirmed"
    )
    return x.report(
        commit=commit,
        arch=arch(),
        target=p.target,
        verdict=verdict,
        claims=[
            f"{same}: a saved session shows its result again in a fresh browser - {same_why}",
            f"{light}: showing a saved session takes no model - {light_why}",
        ],
        first=first,
        second=second,
    )
