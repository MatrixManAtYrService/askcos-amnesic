"""Does the amnesic view do what its panels say, in a real browser?

Step C of PLAN.md. The view is where a user chooses what the page remembers
and what it is allowed to load, and until now it was driven only on a laptop.
One headless Chromium on the reference machine, the shell's page, the view's
own buttons where it has them (`nix/frontend/drive_view.js`), and five claims:

- *A heavy template set waits to be allowed.* Asked first, it is refused with
  its cost, nothing but the replay part is loaded and the reason is on the
  bar; after the Datasets panel's button, the same question is answered.
- *A loaded file is merged with the page's own work.* Every row of the file
  and every row the page already held is there afterwards.
- *A file made against other data is named.* The same file, saying another
  hash for a template set, loads and that set is named as stale.
- *Forgetting leaves nothing behind, and nothing pointing at it.* Forgotten
  rows come back from a file saved before; after forgetting the expansions
  there is no search or result left.
- *A debug recording is a file the comparisons read.* What was asked while
  recording is in it, what was asked before and after is not, and
  `askcos_verify.debug` turns it into callees `live.read_callees` reads.

Upstream's stack is not asked anything.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

from ferment.flow import FlowExperiment, experiment, note, stage

from askcos_verify import datasets, debug, live, stack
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

    # Upstream's stack is not asked anything here. It is brought up because
    # the catalogue is built from the seed, and the seed is a stage on a stack.
    modules: str = "mongo,gateway,template_relevance,fast_filter,scscore,expand_one,mcts"
    profile: str = "bkms"
    #: How long the driver waits for its page.
    minutes: int = 60


def _work(commit: str) -> Path:
    out = STATE / "recordings" / f"amnesic-view-{arch()}-{commit[:12]}"
    out.mkdir(parents=True, exist_ok=True)
    return out


@stage("amnesic-view-warmed-{commit}", uses_stack=False, reads=True)
def warmed(commit: str) -> str:
    """Build what the next stage runs, while a fetch can wait for an attach."""
    run_fetching(
        "nix build --no-link .#browser-view",
        what="building upstream's frontend, the site, the shell and the view's driver",
    )
    return commit


@stage("amnesic-view-driven-{commit}-{key}", uses_stack=False, reads=True)
def driven(warm: str, commit: str, key: str, parquet: str, minutes: int) -> str:
    """Drive the view; the path of what the page said.

    The debug recording is written beside it, as `<path>.recording.json`.
    """
    out = _work(commit) / "answers.json"
    for old in (out, Path(f"{out}.recording.json")):
        old.unlink(missing_ok=True)
    said = run_fetching(
        f"nix run .#browser-view -- {out} {parquet} 8094 {minutes}",
        what="driving the amnesic view in a headless browser",
    )
    for line in (said or "").splitlines():
        if "page threw" in line or "server: 404" in line:
            note(tab=line.split("headless:", 1)[-1].strip()[:400])
    if not out.exists() or not Path(f"{out}.recording.json").exists():
        raise Broken(f"the page left no answers at {out}: see the driver's output above")
    return str(out)


def _flat(keys: dict[str, list[str]]) -> set[tuple[str, str]]:
    return {(table, key) for table, held in keys.items() for key in held}


@experiment()
def amnesic_view(x: FlowExperiment, p: Params) -> dict[str, object]:
    """Drive the amnesic view's panels and judge what each did."""
    commit = stack.pushed_commit(REPO)
    modules = tuple(m.strip() for m in p.modules.split(",") if m.strip())
    x.note(commit=commit, arch=arch())

    stack_name = stack.stack_key(REPO, list(modules))
    deployed: Deployed = upstream_up(stack_name, modules)
    found = present([d.name for d in datasets.wanted(None, p.profile)])
    key = seed_key(found)
    ready = seeded(deployed, key, p.profile, tuple(found))
    parquet = catalogue(ready, key, buyables_files(found))

    path = driven(warmed(commit), commit, key, parquet, p.minutes)
    said = json.loads(Path(path).read_text())
    claims: list[tuple[str, str, str]] = []

    # -- a heavy template set waits ---------------------------------------------------
    guard = said.get("guard")
    what = "a heavy template set waits to be allowed"
    if not guard:
        claims.append(("undecided", what, "this build holds no heavy template set"))
    elif guard["refused"]["status"] != 422 or said["heavy"] not in (guard["refused"]["detail"] or ""):
        claims.append(("refuted", what, f"asked before it was allowed: {guard['refused']}"))
    elif guard["loaded_then"] != ["replay"]:
        claims.append(("refuted", what, f"the refusal loaded {guard['loaded_then']}"))
    elif not guard["bar_then"].startswith("refused: "):
        claims.append(("refuted", what, f"the bar said {guard['bar_then']!r} after the refusal"))
    elif guard["answered"]["status"] != 200 or said["heavy"] not in guard["datasets"]:
        claims.append(("refuted", what, f"after allowing: {guard['answered']}, {guard['datasets']}"))
    else:
        claims.append(
            (
                "confirmed",
                what,
                f"{said['heavy']} refused with its cost, only the replay part loaded and the "
                f"reason on the bar; allowed by the panel's button, answered in "
                f"{guard['ms'] / 1000:.1f} s, the bar back to {guard['bar_after']!r}",
            )
        )

    # -- a merge ----------------------------------------------------------------------
    merge = said["merge"]
    in_file, own, after = _flat(merge["in_file"]), _flat(merge["own"]), _flat(merge["after"])
    what = "a loaded file is merged with the page's own work"
    if not in_file or not own or own & in_file:
        claims.append(("undecided", what, f"{len(in_file)} row(s) in the file, {len(own)} of the page's own"))
    elif after != in_file | own:
        claims.append(
            (
                "refuted",
                what,
                f"{len((in_file | own) - after)} row(s) missing and {len(after - (in_file | own))} "
                f"unaccounted for after the load; the page said {merge['told']}",
            )
        )
    else:
        claims.append(
            (
                "confirmed",
                what,
                f"{len(in_file)} row(s) from the file and {len(own)} of the page's own, all "
                f"{len(after)} there afterwards",
            )
        )

    # -- a stale file -----------------------------------------------------------------
    stale = said["stale"]
    what = "a file made against other data is named"
    if stale["told"]["stale"] == [said["light"]] and stale["named"] == [said["light"]]:
        claims.append(("confirmed", what, f"loaded, and {said['light']} named as differing"))
    else:
        claims.append(("refuted", what, f"the page said {stale}"))

    # -- forgetting -------------------------------------------------------------------
    forget = said["forget"]
    what = "forgetting leaves nothing behind, and nothing pointing at it"
    if merge["emptied"]:
        claims.append(("refuted", what, f"after Forget everything the page held {merge['emptied']}"))
    elif merge["told"]["applied"] != merge["told"]["operations"]:
        claims.append(
            (
                "refuted",
                what,
                f"a file saved before forgetting brought back {merge['told']['applied']} of "
                f"{merge['told']['operations']} row(s)",
            )
        )
    elif forget["after_all"] or forget["dangling"]:
        claims.append(
            ("refuted", what, f"left {forget['after_all']}, {forget['dangling']} row(s) dangling")
        )
    else:
        claims.append(
            (
                "confirmed",
                what,
                f"everything forgotten, {merge['told']['applied']} row(s) back from the earlier "
                f"file; by set {forget.get('set')}, then the expansions {forget['expansions']}, "
                "and no search or result left",
            )
        )

    # -- the debug recording ----------------------------------------------------------
    recording = debug.read(f"{path}.recording.json")
    out = Path(path).parent / "recording"
    counts = debug.write(recording, out)
    callees = live.read_callees(out / "callees.jsonl")
    expected = sum(1 for one in said["recording"]["recorded"] if one.get("precursors") is not None)
    calls = debug.calls(recording)
    what = "a debug recording is a file the comparisons read"
    if counts["callees.jsonl"] != expected or len(callees) != expected:
        claims.append(
            (
                "refuted",
                what,
                f"{expected} expansion(s) asked while recording, {counts['callees.jsonl']} in the "
                f"file and {len(callees)} read",
            )
        )
    elif len(calls) != len(said["recording"]["recorded"]):
        claims.append(
            (
                "refuted",
                what,
                f"{len(said['recording']['recorded'])} request(s) made while recording and "
                f"{len(calls)} in the file: what was asked before or after is in it, or something is not",
            )
        )
    elif not any(call["status"] == 501 and call["detail"] for call in calls):
        claims.append(("refuted", what, "the request this build does not answer has no reason in the file"))
    else:
        kinds = sorted({kind for held in callees.values() for kind, asked in held.items() if asked})
        claims.append(
            (
                "confirmed",
                what,
                f"{len(calls)} request(s) and {expected} expansion(s), none from before or after; "
                f"the callees read hold {', '.join(kinds)}; "
                f"{said['recording']['bytes'] / 1e6:.2f} MB",
            )
        )

    for verdict, what, why in claims:
        x.note(claim=f"{verdict}: {what} - {why}")
    x.note(
        settings=json.dumps(said["settings"]),
        loaded=", ".join(said["loaded"]),
        boot=json.dumps(said["boot"]),
    )
    verdicts = [verdict for verdict, _, _ in claims]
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
        verdict=verdict,
        claims=[f"{verdict}: {what} - {why}" for verdict, what, why in claims],
        said=said,
    )
