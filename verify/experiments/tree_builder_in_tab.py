"""Does upstream's own frontend get a search out of the page?

Stage 4 of PLAN.md's assembly. Stage 3 asked the runtime page in upstream's
words from a test page. Here the page is upstream's frontend, built from its
source with its API client's `fetch` pointed at the page's dispatcher, and it
is used the way a person uses it: a target typed into the planner, One Step pressed, Build
Tree pressed, the result opened in the Tree Explorer.

Upstream's stack is not asked anything. What is checked is that the frontend
and the runtime fit: that every call the frontend makes on that path is one
the page answers, in the shape the frontend reads.

Four claims:

- *One Step expands the target.* The Interactive Path Planner's button gets a
  list of precursors and draws them.
- *The Tree Builder gets its search.* The job finishes, the saved result is
  complete, and the Tree Explorer shows the trees the result says it has,
  with structures drawn.
- *What is not here says so.* A path this build does not answer comes back to
  the frontend's client as a 501 that names it.
- *What the frontend was shown is what was saved.* The page's state file
  replays, with the crates alone, to the digest the page reported.
"""

from __future__ import annotations

import dataclasses
import json
import re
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
    target: str = "CC(=O)Oc1ccccc1C(=O)O"
    # Upstream's stack is not asked anything here. It is brought up because
    # the catalogue is built from the seed, and the seed is a stage on a stack.
    modules: str = "mongo,gateway,template_relevance,fast_filter,scscore,expand_one,mcts"
    profile: str = "bkms"
    #: How long the driver waits for the search and the Tree Explorer.
    minutes: int = 120


def _work(kind: str, commit: str) -> Path:
    out = STATE / "recordings" / f"tree-builder-{arch()}-{kind}-{commit[:12]}"
    out.mkdir(parents=True, exist_ok=True)
    return out


@stage("tree-builder-warmed-{commit}", uses_stack=False, reads=True)
def warmed(commit: str) -> str:
    """Build what the later stages run, while a fetch can wait for an attach."""
    run_fetching(
        "nix build --no-link .#browser-site .#state-replay",
        what="building upstream's frontend, the site, its driver and the replayer",
    )
    return commit


@stage("tree-builder-driven-{commit}-{key}", uses_stack=False, reads=True)
def driven(warm: str, commit: str, key: str, target: str, parquet: str, minutes: int) -> str:
    """Use the Tree Builder in headless chromium; the path of what the page said.

    The state file is written beside it, as `<path>.state.json`.
    """
    work = _work("site", commit)
    asked = work / "target.txt"
    asked.write_text(target + "\n")
    out = work / "answers.json"
    said = run_fetching(
        f"nix run .#browser-site -- {out} {parquet} {asked} 8096 {minutes}",
        what="searching from upstream's Tree Builder in a headless tab",
    )
    for line in (said or "").splitlines():
        if "page: booted" in line or "page threw" in line or "server: 404" in line:
            note(tab=line.split("headless:", 1)[-1].strip()[:400])
    if not out.exists() or not Path(f"{out}.state.json").exists():
        raise Broken(f"the page left no answers at {out}: see the driver's output above")
    return str(out)


@stage("tree-builder-replayed-{commit}-{key}", uses_stack=False, reads=True)
def replayed(warm: str, commit: str, key: str, site: str) -> str:
    """The page's state file through the crates alone; the report's path."""
    work = _work("replay", commit)
    out = work / "replay.json"
    run_fetching(
        f"nix run .#state-replay -- {site}.state.json {out} || test -s {out}",
        what="replaying the page's state file with the crates alone",
    )
    return str(out)


@experiment()
def tree_builder_in_tab(x: FlowExperiment, p: Params) -> dict[str, object]:
    """Search from upstream's Tree Builder in a tab, and replay what it saved."""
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
    site_path = driven(warm, commit, key, p.target, parquet, p.minutes)
    replay_path = replayed(warm, commit, key, site_path)
    site = json.loads(Path(site_path).read_text())
    replay = json.loads(Path(replay_path).read_text())
    search = site["searches"][0]

    # -- the Tree Builder gets its search ---------------------------------------------
    shown = re.search(r"Discovered (\d+) trees?", search.get("shown") or "")
    if search["job"] != "success" or search["result_state"] != "completed":
        built, built_why = (
            "refuted",
            f"the job ended {search['job']} and the result {search['result_state']}: "
            f"{search.get('error')}",
        )
    elif not shown:
        built, built_why = "refuted", "the Tree Explorer never showed the result"
    elif int(shown.group(1)) != search["trees"]:
        built, built_why = (
            "refuted",
            f"the Tree Explorer showed {shown.group(1)} trees and the result holds "
            f"{search['trees']}",
        )
    elif not search["drawn"]:
        built, built_why = "refuted", "the Tree Explorer drew no structure"
    elif not search["trees"]:
        built, built_why = (
            "undecided",
            "the search found no tree, so the Tree Explorer had no route to show",
        )
    else:
        built = "confirmed"
        built_why = (
            f"{search['shown']}; {search['drawn']} structure(s) drawn; "
            f"{search['ms'] / 1000:.0f} s from the button to the finished job"
        )
    x.note(tree_builder=f"{built}: {built_why}")

    # -- one step -----------------------------------------------------------------------
    step = site["step"]
    if step["job"] != "success":
        stepped, stepped_why = "refuted", f"the expansion ended {step['job']}: {step.get('error')}"
    elif step["precursors"] is None:
        stepped, stepped_why = "refuted", "the expansion was answered with no list of precursors"
    elif not step["precursors"]:
        stepped, stepped_why = "undecided", "the target has no precursor, so nothing was drawn"
    elif step["drawn"] < 2:
        stepped = "refuted"
        stepped_why = f"{step['precursors']} precursor set(s) came back and {step['drawn']} structure(s) were drawn"
    else:
        stepped = "confirmed"
        stepped_why = (
            f"{step['precursors']} precursor set(s), {step['drawn']} structure(s) drawn, "
            f"{step['ms'] / 1000:.1f} s from the button"
        )
    x.note(one_step=f"{stepped}: {stepped_why}")

    # -- what is not here says so -----------------------------------------------------
    unported = site["unported"]
    said_so = unported["status"] == 501 and str(unported.get("detail", "")).startswith(
        "not in this build"
    )
    gap = "confirmed" if said_so else "refuted"
    gap_why = f"{unported['status']}: {unported.get('detail')}"
    x.note(unported=f"{gap}: {gap_why}")
    for call in site["missing"]:
        x.note(asked_and_not_here=f"{call['method']} {call['path']}")

    # -- what was shown is what was saved ---------------------------------------------
    if not replay["searches"]:
        saved, saved_why = "undecided", "the state file holds no search"
    elif replay["problems"]:
        saved = "refuted"
        saved_why = f"{len(replay['problems'])} row(s) did not replay: {replay['problems'][0]}"
    elif replay["digest"] != site["digest"]:
        saved = "refuted"
        saved_why = (
            f"the file replays to {replay['digest'][:12]} and the page said {site['digest'][:12]}"
        )
    else:
        saved = "confirmed"
        saved_why = (
            f"{replay['searches']} search(es) and {replay['expansions']} expansion(s) replay, "
            f"with the crates alone, to the page's digest {site['digest'][:12]}"
        )
    x.note(state_file=f"{saved}: {saved_why}")

    x.note(
        boot=json.dumps(site["boot"]),
        model_shown=site.get("model_shown"),
        service_worker=site.get("service_worker"),
        state_megabytes=f"{site['state_bytes'] / 1e6:.1f}",
        user_agent=site.get("user_agent", "")[:200],
    )
    verdicts = [stepped, built, gap, saved]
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
            f"{stepped}: One Step puts the target's precursors on the canvas - {stepped_why}",
            f"{built}: upstream's Tree Builder gets its search from the page - {built_why}",
            f"{gap}: a path this build does not answer says so - {gap_why}",
            f"{saved}: what the frontend was shown is what was saved - {saved_why}",
        ],
        site=site,
        replay={
            k: replay.get(k)
            for k in ("digest", "saved_digest", "searches", "expansions", "problems", "ms")
        },
    )
