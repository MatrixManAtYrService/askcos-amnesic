"""Does the site work as a public host would serve it, and does a visitor decide what it fetches?

Steps 3 and 4 of PLAN.md's order from 2026-12-07. A Pages service puts the
site under a path and cannot hold a gigabyte; the data goes to another
origin, as chunks named by their hash (`amnesic/data.mjs`). A visit meets a
first screen (`web/shell/init.mjs`) that says what would be fetched, from
where and on what terms, and fetches it once approved; a link carries a
configuration in its fragment (`amnesic/profile.mjs`). One headless
Chromium, the app under `/askcos-amnesic/` answered as GitHub's Pages
answers, the data on another port (`nix run .#browser-hosted`), nine visits
and these claims:

- *Nothing is fetched until it is approved.* A bare visit is shown the
  template sets anybody may use; before approval the page has asked the
  data's host for nothing and the app's host for little, and has kept
  nothing.
- *Unplugged after Run, a search still answers.* Once the page has run,
  both hosts stop answering anything. One step and a tree search answer,
  the frontend loads under the path, a structure is drawn through its
  service worker, and the amnesic view's link reads back as what was
  approved.
- *A link to upstream's guest defaults opens to a working planner.* A
  fresh browser, by a link that asks for `reaxys`: the screen offers what
  the link asked, and with both hosts gone after Run a step and a search
  with `reaxys` answer, and a search starts from `reaxys`.
- *A second visit fetches nothing.* The same browser profile again with the
  data's host stopped: straight through with no approval asked, the same
  answers, no request to any other origin, everything from the browser.
- *A folder saved from one browser builds the same world in another.* Step
  6. The browser of the second visit saves its world to a folder
  (`amnesic/folder.mjs`): the chunks it holds, a manifest of them, its
  configuration and its session. A fresh browser, the data's host stopped,
  is given those files on its first screen: it is offered what was saved,
  reads every chunk from the folder and checks it, asks no other origin,
  holds the same datasets and the saved session, and answers the same.
  The folder leaves one browser and reaches the other through the driver,
  which cannot press a browser's own folder dialog.
- *A chunk altered on the host is refused by name.* A host that serves other
  bytes under one chunk's name, ahead of the honest one: the chunk is
  refused, naming that host, and taken from the next.
- *With no honest host, Run is not offered.* The altered host alone: the
  first screen says which file, which chunk and which host, and stops.

- *The buyables are the vendors', and a visitor chooses among them.* A bare
  visit has all six of upstream's vendors ticked, names the six sources, and
  prices acetamide at 0.2 and 4-aminophenol at 1 a gram, which is what
  askcos.mit.edu shows a guest. A fresh browser by a link that ticks one
  vendor is offered that one, fetches no other's file, and answers from it
  alone.

- *Conditions are refused by name where the module was not chosen, and
  answered by a worker of its own where it was.* The condition recommender
  is 155 MB that no search needs. A bare visit asked for conditions is told
  which module, what it costs and where to allow it. A fresh browser by a
  link that names the module fetches it with the rest, and with both hosts
  gone a Suzuki coupling asked as the frontend's tab asks is answered; the
  module's worker is ended and the next request starts it again from what
  the browser kept. That the conditions *are upstream's* is
  `context_recommender_matches`'s claim.

- *Products are refused by name where the forward predictor was not chosen,
  and answered by a worker of its own where it was.* The same, for the
  module behind the Product Prediction tab and "Predict with conditions":
  20 MB of weights and an RDKit of its own. The filter's own route, which
  "Get reaction score" asks, is answered either way. That the products
  *are upstream's* is `forward_wldn5_matches`'s claim.

Upstream's stack is not asked anything, and nothing is seeded: the catalogue
is built from upstream's four seed files by the conversion that was checked
against the collection (`docs/equivalence/pricer.md`), cut a vendor a file.
That a search *agrees* with upstream is other experiments' claim; this one
is about where the bytes come from and when.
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
    """Make the five visits; the path of what the pages said."""
    out = _work(commit) / "answers.json"
    out.unlink(missing_ok=True)
    said = run_fetching(
        f"nix run .#browser-hosted -- {out} {port} {minutes}",
        what="visiting the hosted site five times in a headless browser",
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
    first, second, guest = said["first"], said["second"], said["guest"]
    both, alone = said["altered_then_good"], said["altered_alone"]
    good = said["good"].split("//", 1)[1].strip("/")
    altered = said["altered"].split("//", 1)[1].strip("/")
    app = first["at"].split("//", 1)[1].split("/", 1)[0]
    claims: list[tuple[str, str, str]] = []

    # -- nothing is fetched until it is approved ----------------------------------------
    what = "nothing is fetched until it is approved"
    before = first["init"]["before"]
    if before["state"] != "choosing":
        claims.append(("undecided", what, f"a fresh browser was not shown the first screen: {before['state']}"))
    elif before["hosts"] != [app] or before["cached"]:
        claims.append(("refuted", what, f"before approval the page had asked {before['hosts']} and kept {before['cached']} file(s)"))
    elif before["bytes"] > 1_000_000:
        claims.append(("refuted", what, f"before approval the page had fetched {before['bytes']} bytes: {before['largest']}"))
    elif before["profile"]["sets"] != ["bkms_metabolic"]:
        claims.append(("refuted", what, f"a bare visit was offered {before['profile']['sets']}, not the open tier"))
    elif first["init"]["failed"] or first["init"]["after"]["state"] != "ran":
        claims.append(("refuted", what, f"approved, it did not run: {first['init']}"))
    else:
        claims.append(
            (
                "confirmed",
                what,
                f"a bare visit was offered {before['profile']['sets']}; before approval, {before['requests']} request(s) and "
                f"{before['bytes'] / 1e3:.0f} kB, all of {app}, none of {good}, nothing kept. Approved: "
                f"{first['data']['accepted']} chunk(s) and {sum(first['data']['byHost'].values()) / 1e6:.0f} MB of data from {good}, "
                f"{said['frontend_bytes'] / 1e6:.0f} MB of application and {said['code_bytes'] / 1e6:.0f} MB of runtime from {app}",
            )
        )

    # -- unplugged after Run, a search still answers -------------------------------------
    what = "unplugged after Run, a search still answers"
    front = _steps(first)["the frontend"]
    link = _steps(first)["the link"]
    data = first["data"]
    why = _answered(first)
    if len(first["init"]["unplugged"]) != 2:
        claims.append(("undecided", what, f"the hosts were not both stopped: {first['init']['unplugged']}"))
    elif first["site"] != "/askcos-amnesic/" or first["isolated"]:
        claims.append(("undecided", what, f"served at {first['site']}, isolated {first['isolated']}: not the case meant"))
    elif why:
        claims.append(("refuted", what, f"with both hosts gone, {why}"))
    elif list(data["byHost"]) != [good] or data["refused"] or data["requests"] != data["accepted"]:
        claims.append(("refuted", what, f"the data came from {data['byHost']} in {data['requests']} request(s), refused {data['refused']}"))
    elif data["fromStore"] != data["accepted"]:
        claims.append(("refuted", what, f"{data['fromStore']} chunk(s) read from the browser of the {data['accepted']} fetched"))
    elif front.get("threw") or not front["place"].startswith("/askcos-amnesic/") or front["worker_scope"] != "/askcos-amnesic/":
        claims.append(("refuted", what, f"the frontend under the path: {front}"))
    elif front["drawn"].get("status") != 200 or "svg" not in (front["drawn"].get("type") or ""):
        claims.append(("refuted", what, f"a structure asked of the service worker: {front['drawn']}"))
    elif link.get("threw") or not link.get("same"):
        claims.append(("refuted", what, f"the amnesic view's link is not the approved configuration: {link}"))
    else:
        steps = _steps(first)
        claims.append(
            (
                "confirmed",
                what,
                f"both hosts stopped once the page had run, under {first['site']} with no isolation: "
                f"{steps['one step']['precursors']} precursor(s), a search of {steps['a search']['chemicals']} chemical(s) and "
                f"{steps['a search']['routes']} route(s), all {data['fromStore']} chunk(s) read from {data['store']}; "
                f"the frontend at {front['place']}, a structure drawn through its worker; the link reads back as approved",
            )
        )

    # -- a link to upstream's guest defaults opens to a working planner -----------------------
    what = "a link to upstream's guest defaults opens to a working planner"
    asked = guest["init"]["before"]
    why = _answered(guest)
    if asked["state"] != "choosing" or asked["profile"]["sets"] != ["reaxys"] or asked["profile"]["start"]["set"] != "reaxys":
        claims.append(("refuted", what, f"the first screen did not offer what the link asked: {asked['state']}, {asked['profile']}"))
    elif asked["hosts"] != [app] or asked["cached"]:
        claims.append(("refuted", what, f"before approval the page had asked {asked['hosts']} and kept {asked['cached']} file(s)"))
    elif guest["init"]["failed"] or len(guest["init"]["unplugged"]) != 2:
        claims.append(("undecided", what, f"it did not run with both hosts stopped: {guest['init']['failed']}, {guest['init']['unplugged']}"))
    elif why or guest.get("model") != "reaxys":
        claims.append(("refuted", what, f"asked of {guest.get('model')}: {why}"))
    elif "reaxys" not in guest["datasets"] or "bkms_metabolic" in guest["datasets"]:
        claims.append(("refuted", what, f"the datasets that answered: {guest['datasets']}"))
    elif (guest["init"]["starting"] or {}).get("model") != "reaxys":
        claims.append(("refuted", what, f"a search would start from {guest['init']['starting']}"))
    else:
        steps = _steps(guest)
        claims.append(
            (
                "confirmed",
                what,
                f"the screen offered reaxys alone; approved, {sum(guest['data']['byHost'].values()) / 1e6:.0f} MB of data; "
                f"with both hosts stopped, {steps['one step']['precursors']} precursor(s) and a search of "
                f"{steps['a search']['chemicals']} chemical(s) with reaxys, which is what a search starts from, "
                + ("for thirty seconds" if guest["init"]["starting"]["iterations"] is None
                   else f"at {guest['init']['starting']['iterations']} iterations"),
            )
        )

    # -- the buyables are the vendors', and a visitor chooses among them ---------------------
    what = "the buyables are the vendors', and a visitor chooses among them"
    vendors = ["chembridge", "chemspace", "emolecules", "labnetwork", "mcule", "sigma_aldrich"]
    all_six = _steps(first).get("the buyables", {})
    one = said["one_vendor"]
    only = _steps(one).get("the buyables", {})
    priced = all_six.get("priced") or {}
    acetamide, aminophenol = (priced.get("CC(N)=O") or {}).get("ppg"), (priced.get("Nc1ccc(O)cc1") or {}).get("ppg")
    asked = one["init"]["before"]
    others = [path for path in (one.get("data") or {}).get("files", {}) if path.startswith("catalogue/") and path != "catalogue/SA.parquet"]
    if first["init"]["before"]["profile"].get("catalogues") != vendors:
        claims.append(("refuted", what, f"a bare visit was offered {first['init']['before']['profile'].get('catalogues')}"))
    elif all_six.get("sources") != ["CB", "CS", "EM", "LN", "MC", "SA"]:
        claims.append(("refuted", what, f"with every vendor ticked the sources are {all_six.get('sources')}: {all_six}"))
    elif (acetamide, aminophenol) != (0.2, 1):
        claims.append(("refuted", what, f"acetamide {acetamide} and 4-aminophenol {aminophenol} a gram, where upstream shows 0.2 and 1"))
    elif asked["state"] != "choosing" or asked["profile"].get("catalogues") != ["sigma_aldrich"]:
        claims.append(("refuted", what, f"the first screen did not offer what the link asked: {asked['state']}, {asked['profile']}"))
    elif one["init"]["failed"] or _answered(one):
        claims.append(("refuted", what, f"with one vendor: {one['init']['failed'] or _answered(one)}"))
    elif only.get("sources") != ["SA"] or any((price or {}).get("source") not in (None, "SA") for price in (only.get("priced") or {}).values()):
        claims.append(("refuted", what, f"with Sigma-Aldrich alone ticked: {only}"))
    elif others:
        claims.append(("refuted", what, f"with Sigma-Aldrich alone ticked the page fetched {others}"))
    else:
        claims.append(
            (
                "confirmed",
                what,
                f"all six ticked: sources {', '.join(all_six['sources'])}, acetamide {acetamide} and 4-aminophenol {aminophenol} a gram, "
                f"a search with {_steps(first)['a search']['routes']} route(s); by a link ticking Sigma-Aldrich alone: source SA only, "
                f"acetamide {(only['priced'].get('CC(N)=O') or {}).get('ppg')} a gram, no other vendor's file fetched, "
                f"a search with {_steps(one)['a search']['routes']} route(s)",
            )
        )

    # -- a search with no count runs by the clock, and is kept as a count -------------------
    what = "a search with no count of iterations runs by the clock, and is kept as the count it reached"
    clocked = _steps(first).get("by the clock", {})
    clock = clocked.get("clock") or {}
    if clocked.get("status") != 200 or not clock:
        claims.append(("refuted", what, f"the search bounded by its expansion_time: {clocked}"))
    elif clock["seconds"] != 4 or clock["elapsed"] < 4 or not clock["iterations"] or clocked["iterations"] != clock["iterations"]:
        claims.append(("refuted", what, f"asked for 4 s: {clocked}"))
    elif clocked["kept_as"] is None or clocked["kept_as"] < clock["iterations"]:
        claims.append(("refuted", what, f"it reached {clock['iterations']} iteration(s) and was kept as {clocked['kept_as']}"))
    elif not clocked["again_same"] or clocked["rows_after"] != 1 or clocked["again_ms"] >= 4000:
        claims.append(("refuted", what, f"asked again it was not that search replayed: {clocked}"))
    elif (first["init"]["starting"] or {}).get("iterations") is not None:
        claims.append(("refuted", what, f"a bare visit's search would start from {first['init']['starting']}, not from the clock"))
    else:
        claims.append(
            (
                "confirmed",
                what,
                f"asked for 4 s it ran {clock['elapsed']:.1f} s and {clock['iterations']} iteration(s), and is kept as a search of "
                f"{clocked['kept_as']}; asked again, the same answer in {clocked['again_ms']} ms with no second run; "
                f"a bare visit's searches start from the clock",
            )
        )

    # -- a molecule is drawn with upstream's abbreviations ------------------------------------
    what = "a molecule is drawn with upstream's abbreviations"
    bonds = _steps(first).get("the frontend", {}).get("abbreviated")
    if bonds != 8:
        claims.append(("refuted", what, f"paracetamol drawn with {bonds} bond(s), where the amide condensed to NHAc leaves 8 of 11"))
    else:
        claims.append(("confirmed", what, "paracetamol drawn through the frontend's worker has 8 bonds of its 11: the amide is NHAc"))

    # -- precedent counts are upstream's, and a visitor chooses among them -------------------
    what = "a chemical's precedent counts are upstream's, from the corpora a visitor chose"
    bare = _steps(first).get("the precedents", {})
    asked = _steps(guest).get("the precedents", {})
    aminophenol, ethanol, none = "Nc1ccc(O)cc1", "OCC", {"as_reactant": 0, "as_product": 0}
    seen = {"as_reactant": 9262, "as_product": 2078}  # what askcos.mit.edu showed a guest, 2026-12-07
    if bare.get("approved") != ["precedents_bkms"]:
        claims.append(("refuted", what, f"a bare visit was offered {bare.get('approved')}"))
    elif bare["every"].get(ethanol) != {"as_reactant": 7, "as_product": 3} or bare["bkms"] != bare["every"]:
        claims.append(("refuted", what, f"with BKMS's counts, ethanol where upstream's stack answers 7 and 3: {bare}"))
    elif bare["reaxys"].get(aminophenol) != none or bare["bkms_metabolic"].get(ethanol) != none:
        claims.append(("refuted", what, f"a corpus not held, or a name no row carries, counted something: {bare}"))
    elif asked.get("approved") != ["precedents_reaxys"]:
        claims.append(("refuted", what, f"the guest link was offered {asked.get('approved')}"))
    elif asked["reaxys"].get(aminophenol) != seen or asked["every"].get(aminophenol) != seen:
        claims.append(("refuted", what, f"with Reaxys's counts, 4-aminophenol where MIT shows 9262 and 2078: {asked}"))
    elif asked["bkms"].get(ethanol) != none:
        claims.append(("refuted", what, f"BKMS's counts were not ticked and counted something: {asked}"))
    elif not asked["search"]["counted"]:
        claims.append(("refuted", what, f"no chemical of the guest's search carries a count: {asked['search']}"))
    else:
        claims.append(
            (
                "confirmed",
                what,
                f"a bare visit holds BKMS's: ethanol 7 as reactant and 3 as product, nothing for Reaxys, and nothing asked by the "
                f"template set's name, as upstream; by the guest link, Reaxys's: 4-aminophenol 9262 and 2078, which is what MIT "
                f"shows, and {asked['search']['counted']} of a search's {asked['search']['chemicals']} chemical(s) carry a count",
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
    elif second["init"]["before"]["state"] != "ran":
        claims.append(("refuted", what, f"the same browser was asked to approve again: {second['init']['before']['state']}"))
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
                f"the data's host stopped: straight through with no approval asked, the same answers, {again['fromStore']} chunk(s) and "
                f"{again['fromStoreBytes'] / 1e6:.0f} MB from {again['store']}, no request to any other origin "
                f"({said['second_page']['requests']} request(s) in all against the first visit's {said['first_page']['requests']})",
            )
        )

    # -- a world saved to a folder is built again from it --------------------------------
    what = "a folder saved from one browser builds the same world in another, with no host asked for data"
    saves, moved = said["saves"], said["from_folder"]
    saved = _steps(saves).get("saved to a folder", {})
    given = moved["init"]["before"].get("folder") or {}
    held = moved.get("data") or {}
    why = None if moved["init"]["failed"] else _answered(moved)
    differing = [] if why or moved["init"]["failed"] else [
        name for name in ("one step", "a search")
        if {k: v for k, v in _steps(saves)[name].items() if k != "ms"} != {k: v for k, v in _steps(moved)[name].items() if k != "ms"}
    ]
    wanted = {"manifest.json", "profile.json", "session.amnesic.json"}
    new = _steps(moved).get("something new", {})
    if saved.get("threw") or not saved.get("chunks"):
        claims.append(("refuted", what, f"the world was not saved: {saved}"))
    elif not wanted <= set(saved["files"]) or len(saved["files"]) != saved["chunks"] + len(wanted):
        claims.append(("refuted", what, f"the folder is not a manifest, a profile, a session and {saved['chunks']} chunk(s): {saved['files'][-4:]}"))
    elif saved["chunks"] != data["accepted"] or saved["bytes"] != sum(data["byHost"].values()):
        claims.append(("refuted", what, f"saved {saved['chunks']} chunk(s) and {saved['bytes']} bytes of the {data['accepted']} and {sum(data['byHost'].values())} fetched"))
    elif not given.get("shown") or given.get("incomplete") or given.get("profile") != saves["init"]["before"]["profile"]:
        claims.append(("refuted", what, f"the first screen, given the folder: {given}"))
    elif moved["init"]["failed"]:
        claims.append(("refuted", what, f"given the folder, it did not run: {moved['init']['failed']}"))
    elif why:
        claims.append(("refuted", what, f"built from the folder, {why}"))
    elif list(held["byHost"]) != ["folder"] or held["byHost"]["folder"] != saved["bytes"] or held["refused"]:
        claims.append(("refuted", what, f"the data came from {held['byHost']}, refused {held['refused']}"))
    elif said["folder_page"]["elsewhere"]:
        claims.append(("refuted", what, f"another origin was asked: {said['folder_page']['elsewhere'][:3]}"))
    elif new.get("status") != 200 or not new.get("precursors"):
        claims.append(("refuted", what, f"asked something the saved session does not hold: {new}"))
    elif not moved["hashes"] or any(saves["hashes"].get(name) != one for name, one in moved["hashes"].items()):
        claims.append(("refuted", what, f"not the datasets that were saved: {moved['hashes']} against {saves['hashes']}"))
    elif not saves["session_after"]["searches"] or moved["session_before"] != saves["session_after"]:
        claims.append(("refuted", what, f"the session held {moved['session_before']} where {saves['session_after']} was saved"))
    elif differing:
        claims.append(("refuted", what, f"different answers from the folder for {differing}"))
    else:
        claims.append(
            (
                "confirmed",
                what,
                f"saved: {saved['chunks']} chunk(s) and {saved['bytes'] / 1e6:.0f} MB of {len(saved['datasets'])} dataset(s), the configuration and a "
                f"session of {saves['session_after']['searches']} search(es) and {saves['session_after']['expansions']} expansion(s). A fresh browser "
                f"with the data's host stopped, given the folder's files: offered what was saved, {held['byHost']['folder'] / 1e6:.0f} MB read from "
                f"the folder and checked, no other origin asked, the same {len(moved['hashes'])} dataset hash(es), the session there before "
                f"anything was asked, the same answers, and {new['precursors']} precursor(s) for a molecule the session did not hold. "
                "The browser's own folder dialog is not driven",
            )
        )

    # -- reaction conditions, where the module was chosen ----------------------------------
    what = "conditions are refused by name where the module was not chosen, and answered by a worker of its own where it was"
    module = "context_recommender"
    chose = said["with_conditions"]
    bare = _steps(first).get("conditions", {})
    got = _steps(chose).get("conditions", {})
    fetched = (chose.get("data") or {}).get("byHost", {})
    told, again_told = got.get("told") or {}, got.get("reloaded_told") or {}
    refusal = (bare.get("first") or {}).get("detail") or ""
    if bare.get("threw") or got.get("threw"):
        claims.append(("refuted", what, f"the step threw: {bare.get('threw') or got.get('threw')}"))
    elif bare.get("chosen") or not bare.get("offered") or bare["first"].get("status") != 422 \
            or module not in refusal or "MB" not in refusal or "amnesic view" not in refusal:
        claims.append(("refuted", what, f"a bare visit, asked for conditions: {bare}"))
    elif module not in chose["init"]["before"]["profile"].get("modules", []) \
            or "kept" not in chose["init"]["after"]["notes"].get(module, ""):
        claims.append(("refuted", what, f"the link's first screen: {chose['init']['before']['profile']}, {chose['init']['after']['notes']}"))
    elif chose["init"]["failed"] or len(chose["init"]["unplugged"]) != 2:
        claims.append(("undecided", what, f"it did not run with both hosts stopped: {chose['init']['failed']}, {chose['init']['unplugged']}"))
    elif (got.get("first") or {}).get("state") != "SUCCESS" or len(got["first"]["conditions"]) != 10 or not got.get("shape"):
        claims.append(("refuted", what, f"asked as the frontend asks, with the module chosen: {got.get('first')}"))
    elif got["first"]["conditions"][0][1:4] != ["CCO.O", "O=C([O-])[O-].[K+]", ""]:
        claims.append(("refuted", what, f"a Suzuki coupling's first condition: {got['first']['conditions'][0]}"))
    elif not got.get("same") or not got.get("unloaded") or not got.get("reloaded_same"):
        claims.append(("refuted", what, f"asked again {got.get('same')}, unloaded {got.get('unloaded')}, loaded again {got.get('reloaded_same')}"))
    elif told.get("data", {}).get("requests") or again_told.get("data", {}).get("requests") \
            or not again_told.get("data", {}).get("fromStoreBytes"):
        claims.append(("refuted", what, f"the worker's data: {told.get('data')}, and started again {again_told.get('data')}"))
    elif (got.get("not_a_reaction") or {}).get("state") != "FAILURE" or "not reactants>agents>product" not in (got.get("bar") or ""):
        claims.append(("refuted", what, f"a request that is not a reaction: {got.get('not_a_reaction')}, and the bar said {got.get('bar')!r}"))
    elif (got.get("cleaned") or {}).get("status") != 200 or len(got["cleaned"]["result"]) != 3 or (got.get("v2") or {}).get("status") != 501:
        claims.append(("refuted", what, f"the cleaned route {got.get('cleaned')}, a v2 route {got.get('v2')}"))
    else:
        claims.append(
            (
                "confirmed",
                what,
                f"a bare visit: 422, {refusal!r}. By a link that names the module: fetched with the rest "
                f"({sum(fetched.values()) / 1e6:.0f} MB in all), and with both hosts gone a Suzuki coupling asked as the frontend's tab asks "
                f"answered {len(got['first']['conditions'])} conditions in {got['first']['ms']} ms, the worker's start and "
                f"{told['data']['fromStoreBytes'] / 1e6:.0f} MB read from the browser included, and {got['again']['ms']} ms again; the first is "
                f"{got['first']['conditions'][0]}. The worker's WASM memory is {told['memory'] / 1e6:.0f} MB. Ended and asked again: the same "
                f"answer in {got['reloaded']['ms']} ms, no host asked. Not a reaction: a failed task, and the bar says why. "
                "The cleaned route answers; a v2 route is a 501 by name",
            )
        )

    # -- the product of a reaction, where the module was chosen ------------------------------
    what = "products are refused by name where the forward predictor was not chosen, and answered by a worker of its own where it was"
    module = "forward_wldn5"
    bare = _steps(first).get("products", {})
    got = _steps(chose).get("products", {})
    told, again_told = got.get("told") or {}, got.get("reloaded_told") or {}
    refusal = (bare.get("first") or {}).get("detail") or ""
    listed = got.get("status") or {}
    if bare.get("threw") or got.get("threw"):
        claims.append(("refuted", what, f"the step threw: {bare.get('threw') or got.get('threw')}"))
    elif bare.get("chosen") or not bare.get("offered") or bare["first"].get("status") != 422 \
            or module not in refusal or "MB" not in refusal or "amnesic view" not in refusal:
        claims.append(("refuted", what, f"a bare visit, asked for a product: {bare}"))
    elif module not in chose["init"]["before"]["profile"].get("modules", []) \
            or "kept" not in chose["init"]["after"]["notes"].get(module, ""):
        claims.append(("refuted", what, f"the link's first screen: {chose['init']['before']['profile']}, {chose['init']['after']['notes']}"))
    elif chose["init"]["failed"] or len(chose["init"]["unplugged"]) != 2:
        claims.append(("undecided", what, f"it did not run with both hosts stopped: {chose['init']['failed']}, {chose['init']['unplugged']}"))
    elif (got.get("first") or {}).get("state") != "SUCCESS" or got["first"].get("said") != 200 or not got.get("shape"):
        claims.append(("refuted", what, f"asked as the frontend asks, with the module chosen: {got.get('first')}"))
    elif got["first"]["products"][0]["outcome"] != "Cc1ccc(-c2ccccc2)cc1":
        claims.append(("refuted", what, f"a Suzuki coupling's first product: {got['first']['products'][0]}"))
    elif sorted(listed.get("available_model_names") or []) != ["pistachio", "uspto_500k"]:
        claims.append(("refuted", what, f"what the frontend lists the models from: {listed}"))
    elif not got.get("same") or not got.get("unloaded") or not got.get("reloaded_same"):
        claims.append(("refuted", what, f"asked again {got.get('same')}, unloaded {got.get('unloaded')}, loaded again {got.get('reloaded_same')}"))
    elif told.get("data", {}).get("requests") or again_told.get("data", {}).get("requests") \
            or not again_told.get("data", {}).get("fromStoreBytes"):
        claims.append(("refuted", what, f"the worker's data: {told.get('data')}, and started again {again_told.get('data')}"))
    elif (got.get("other_model") or {}).get("state") != "SUCCESS" or (got.get("too_small") or {}).get("said") != 500:
        claims.append(("refuted", what, f"the other model {got.get('other_model')}, and too few atoms {got.get('too_small')}"))
    elif (got.get("other_backend") or {}).get("status") != 501 or not isinstance((got.get("score") or {}).get("score"), float):
        claims.append(("refuted", what, f"another backend {got.get('other_backend')}, the filter's score {got.get('score')}"))
    else:
        memory = told.get("memory") or {}
        claims.append(
            (
                "confirmed",
                what,
                f"a bare visit: 422, {refusal!r}. By a link that names the module, with both hosts gone, a Suzuki coupling with its "
                f"conditions asked as the frontend's tab asks answered {got['first']['count']} products in {got['first']['ms']} ms, the "
                f"worker's start and {told['data']['fromStoreBytes'] / 1e6:.0f} MB read from the browser included, and {got['again']['ms']} ms "
                f"again; the first is {got['first']['products'][0]['outcome']} at {got['first']['products'][0]['prob']:.3f}. The worker's two "
                f"WASM memories are {((memory.get('networks') or 0) + (memory.get('chemistry') or 0)) / 1e6:.0f} MB, on RDKit {told.get('rdkit')}. "
                f"Ended and asked again: the same answer in {got['reloaded']['ms']} ms, no host asked. The other model answers in "
                f"{got['other_model']['ms']} ms; two atoms are an answer that says 500; a sequence backend is a 501 by name; and the "
                f"filter's own route scores the reaction {got['score']['score']:.3f} in {got['score']['ms']} ms",
            )
        )

    # -- a chunk altered on the host is refused by name ----------------------------------
    what = "a chunk altered on the host is refused by name"
    refused = both["data"]["refused"]
    why = _answered(both)
    if why:
        claims.append(("refuted", what, f"with an honest host after the altered one, {why}"))
    elif len(refused) != 1 or refused[0]["host"] != altered or refused[0]["sha256"] != said["chunk"] \
            or "served other bytes" not in refused[0]["why"]:
        claims.append(("refuted", what, f"refusals with both hosts: {refused}"))
    elif not both["data"]["byHost"].get(good):
        claims.append(("refuted", what, f"the refused chunk did not come from the honest host: {both['data']['byHost']}"))
    else:
        claims.append(
            (
                "confirmed",
                what,
                f"{refused[0]['why']} from {altered}, for chunk {refused[0]['chunk'] + 1} of {refused[0]['path']}; "
                f"taken from {good}, and the search answered",
            )
        )

    # -- with no honest host, Run is not offered ------------------------------------------
    what = "with no honest host, Run is not offered"
    lone = alone["init"]
    said_why = lone["failed"] or ""
    if not lone["failed"]:
        claims.append(("refuted", what, f"with only the altered host the page ran: {lone['after']}"))
    elif altered not in said_why or "model/bkms_metabolic/model.onnx: chunk 1 of" not in said_why:
        claims.append(("refuted", what, f"the failure did not name the file, the chunk and the host: {said_why!r}"))
    elif lone["run_offered"] or lone["after"]["state"] != "failed":
        claims.append(("refuted", what, f"Run was offered, or the screen is not at its failure: {lone['after']['state']}"))
    else:
        claims.append(("confirmed", what, f"the first screen stopped at {said_why!r}, and offered no Run"))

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
