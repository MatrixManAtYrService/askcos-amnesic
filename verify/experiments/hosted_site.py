"""Does the site work as a public host would serve it, and is its data what it says?

Step 3 of PLAN.md's order from 2026-12-07. The site was only ever served at
the root of a host that also held its data. A Pages service puts it under a
path and cannot hold a gigabyte; the data goes to another origin, as chunks
named by their hash (`amnesic/data.mjs`). One headless Chromium, the app
under `/askcos-amnesic/` answered as GitHub's Pages answers, the data on
another port (`nix run .#browser-hosted`), four visits and three claims:

- *The hosted page runs a search.* Under the path, with no isolation
  headers: one step and a tree search answer, every byte of data came from
  the data's host, the frontend's router and service worker are under the
  path and a structure is drawn through that worker.
- *A second visit fetches nothing.* The same browser profile again with the
  data's host stopped: the same answers, no request to any other origin,
  everything from the origin's storage.
- *A chunk altered on the host is refused by name.* A host that serves other
  bytes under one chunk's name, ahead of the honest one: the chunk is
  refused, naming that host, and taken from the next; with no honest host
  the question fails saying which file, which chunk and which host, and the
  set is not loaded.

Upstream's stack is not asked anything, and nothing is seeded: the catalogue
is the page's six-row fixture. That a search *agrees* with upstream is other
experiments' claim; this one is about where the bytes come from.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

from ferment.flow import FlowExperiment, experiment, note, stage

from askcos_verify import stack
from askcos_verify.stages import REPO, STATE, Broken, arch, run_fetching


@dataclasses.dataclass
class Params:
    """What the run was submitted with (`--param name=value`)."""

    #: How long the driver waits for each visit's page.
    minutes: int = 30
    port: int = 8090


def _work(commit: str) -> Path:
    out = STATE / "recordings" / f"hosted-site-{arch()}-{commit[:12]}"
    out.mkdir(parents=True, exist_ok=True)
    return out


@stage("hosted-site-warmed-{commit}", uses_stack=False, reads=True)
def warmed(commit: str) -> str:
    """Build what the next stage runs, while a fetch can wait for an attach."""
    run_fetching(
        "nix build --no-link .#browser-hosted",
        what="building the site, its data as chunks, and the driver",
    )
    return commit


@stage("hosted-site-driven-{commit}", uses_stack=False, reads=True)
def driven(warm: str, commit: str, minutes: int, port: int) -> str:
    """Make the four visits; the path of what the pages said."""
    out = _work(commit) / "answers.json"
    out.unlink(missing_ok=True)
    said = run_fetching(
        f"nix run .#browser-hosted -- {out} {port} {minutes}",
        what="visiting the hosted site four times in a headless browser",
    )
    for line in (said or "").splitlines():
        if "page threw" in line or "server: 404" in line:
            note(tab=line.split("headless:", 1)[-1].strip()[:400])
    if not out.exists():
        raise Broken(f"the visits left no answers at {out}: see the driver's output above")
    return str(out)


def _steps(visit: dict) -> dict[str, dict]:
    return {one["name"]: one for one in visit["steps"]}


def _answered(visit: dict) -> str | None:
    """Why this visit's questions were not answered, or None."""
    steps = _steps(visit)
    one, search = steps["one step"], steps["a search"]
    if one.get("status") != 200 or not one.get("precursors"):
        return f"one step: {one}"
    if search.get("state") != "SUCCESS" or not search.get("chemicals"):
        return f"the search: {search}"
    return None


@experiment()
def hosted_site(x: FlowExperiment, p: Params) -> dict[str, object]:
    """Visit the site as a public host would serve it, and judge what it did."""
    commit = stack.pushed_commit(REPO)
    x.note(commit=commit, arch=arch())
    path = driven(warmed(commit), commit, p.minutes, p.port)
    said = json.loads(Path(path).read_text())
    first, second = said["first"], said["second"]
    both, alone = said["altered_then_good"], said["altered_alone"]
    good = said["good"].split("//", 1)[1].strip("/")
    altered = said["altered"].split("//", 1)[1].strip("/")
    claims: list[tuple[str, str, str]] = []

    # -- the hosted page runs a search ------------------------------------------------
    what = "the hosted page runs a search"
    front = _steps(first)["the frontend"]
    data = first["data"]
    why = _answered(first)
    if why:
        claims.append(("refuted", what, why))
    elif first["site"] != "/askcos-amnesic/" or first["isolated"]:
        claims.append(("undecided", what, f"served at {first['site']}, isolated {first['isolated']}: not the case meant"))
    elif list(data["byHost"]) != [good] or data["fromStore"] or data["refused"]:
        claims.append(("refuted", what, f"the data came from {data['byHost']}, {data['fromStore']} kept, refused {data['refused']}"))
    elif front.get("threw") or not front["place"].startswith("/askcos-amnesic/") or front["worker_scope"] != "/askcos-amnesic/":
        claims.append(("refuted", what, f"the frontend under the path: {front}"))
    elif front["drawn"].get("status") != 200 or "svg" not in (front["drawn"].get("type") or ""):
        claims.append(("refuted", what, f"a structure asked of the service worker: {front['drawn']}"))
    else:
        steps = _steps(first)
        claims.append(
            (
                "confirmed",
                what,
                f"under {first['site']} with no isolation: {steps['one step']['precursors']} precursor(s), a search of "
                f"{steps['a search']['chemicals']} chemical(s) and {steps['a search']['routes']} route(s); "
                f"{data['accepted']} chunk(s), {sum(data['byHost'].values()) / 1e6:.0f} MB, all from {good}; "
                f"the frontend at {front['place']}, its worker's scope {front['worker_scope']}, a structure drawn through it",
            )
        )

    # -- a second visit fetches nothing ------------------------------------------------
    what = "a second visit fetches nothing"
    again = second["data"]
    elsewhere = said["second_page"]["elsewhere"]
    why = _answered(second)
    same = [
        name for name in ("one step", "a search")
        if {k: v for k, v in _steps(first)[name].items() if k != "ms"} != {k: v for k, v in _steps(second)[name].items() if k != "ms"}
    ]
    if not said["first_page"]["elsewhere"]:
        claims.append(("undecided", what, "the first visit asked no other origin either, so there was nothing to keep"))
    elif why:
        claims.append(("refuted", what, f"with the data's host stopped, {why}"))
    elif again["requests"] or elsewhere:
        claims.append(("refuted", what, f"{again['requests']} request(s) for data; other origins asked: {elsewhere[:3]}"))
    elif again["fromStore"] != data["accepted"] or again["fromStoreBytes"] != sum(data["byHost"].values()):
        claims.append(("refuted", what, f"{again['fromStore']} chunk(s) kept of the {data['accepted']} fetched"))
    elif same:
        claims.append(("refuted", what, f"different answers the second time for {same}"))
    else:
        claims.append(
            (
                "confirmed",
                what,
                f"the data's host stopped: the same answers, {again['fromStore']} chunk(s) and "
                f"{again['fromStoreBytes'] / 1e6:.0f} MB from {again['store']}, no request to any other origin "
                f"({said['second_page']['requests']} request(s) in all against the first visit's {said['first_page']['requests']})",
            )
        )

    # -- a chunk altered on the host is refused by name ----------------------------------
    what = "a chunk altered on the host is refused by name"
    refused = both["data"]["refused"]
    lone = _steps(alone)["one step"]
    why = _answered(both)
    if why:
        claims.append(("refuted", what, f"with an honest host after the altered one, {why}"))
    elif len(refused) != 1 or refused[0]["host"] != altered or refused[0]["sha256"] != said["chunk"] \
            or "served other bytes" not in refused[0]["why"]:
        claims.append(("refuted", what, f"refusals with both hosts: {refused}"))
    elif both["data"]["byHost"].get(good) != refused[0].get("bytes", both["data"]["byHost"].get(good)) \
            or not both["data"]["byHost"].get(good):
        claims.append(("refuted", what, f"the refused chunk did not come from the honest host: {both['data']['byHost']}"))
    elif lone.get("status") == 200:
        claims.append(("refuted", what, f"with only the altered host the question was answered: {lone}"))
    elif altered not in (lone.get("detail") or "") or "model/bkms_metabolic/model.onnx: chunk 1 of" not in (lone.get("detail") or ""):
        claims.append(("refuted", what, f"with only the altered host the failure did not name it: {lone}"))
    elif "bkms_metabolic" in alone["datasets"]:
        claims.append(("refuted", what, "with only the altered host the set is recorded as loaded"))
    else:
        claims.append(
            (
                "confirmed",
                what,
                f"{refused[0]['why']} from {altered}, for chunk {refused[0]['chunk'] + 1} of {refused[0]['path']}; "
                f"taken from {good} and the search answered. With {altered} alone: {lone['status']}, {lone['detail']!r}, "
                "and the set not loaded",
            )
        )

    for verdict, what, why in claims:
        x.note(claim=f"{verdict}: {what} - {why}")
    x.note(app_mb=round(said["app_bytes"] / 1e6), data_mb=round(said["data_bytes"] / 1e6))
    verdicts = [verdict for verdict, _, _ in claims]
    verdict = "refuted" if "refuted" in verdicts else "undecided" if "undecided" in verdicts else "confirmed"
    return x.report(
        commit=commit,
        arch=arch(),
        verdict=verdict,
        claims=[f"{verdict}: {what} - {why}" for verdict, what, why in claims],
        app_bytes=said["app_bytes"],
        data_bytes=said["data_bytes"],
        said=said,
    )
