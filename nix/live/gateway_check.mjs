// Build-time check of the page's half: the dispatcher, the queue, the state
// file and the gateway over them, with the runtime behind a message port as
// it is in a tab.
//
// usage: node gateway_check.mjs <dirs.json> <catalogue.parquet>
//
// Under node there is no worker to start, so the runtime is served on one end
// of a `MessageChannel` and called from the other. Arguments and results
// cross by structured clone exactly as they do between a page and its worker;
// what this cannot see is a browser, which is the fermenter's to check.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

import { loadRuntime, nodeIo } from "./load.mjs";

const [dirsPath, cataloguePath] = process.argv.slice(2);
const dirs = { ...JSON.parse(readFileSync(resolve(dirsPath), "utf8")), cataloguePath };
const load = (path) => import(pathToFileURL(resolve(path)).href);
const at = (rel) => load(`${dirs.runtimeDir}/${rel}`);
const { serve, client } = await at("amnesic/rpc.mjs");
const { makeJobs } = await at("amnesic/jobs.mjs");
const { makeStore, loadStore, Unreadable } = await at("amnesic/state.mjs");
const { makeDispatcher } = await at("amnesic/dispatch.mjs");
const { canonical } = await at("amnesic/digest.mjs");
const { makeGateway, replayStore, rowsOf, digestOf } = await at("web/runtime/gateway.mjs");
const { assembleModules, plannersOf } = await at("web/runtime/assemble.mjs");

const failures = [];
const check = (what, ok, detail = "") => {
  console.log(`${ok ? "ok  " : "FAIL"} ${what}${detail ? `: ${detail}` : ""}`);
  if (!ok) failures.push(what);
};
const raises = async (kind, body) => {
  try {
    await body();
  } catch (error) {
    return error instanceof kind ? error.message : `the wrong error: ${error}`;
  }
  return "";
};

// -- the queue, alone --------------------------------------------------------------
{
  let n = 0;
  const jobs = makeJobs({ newId: () => `job-${++n}`, now: () => 0 });
  const order = [];
  const first = jobs.submit("slow", async () => {
    await new Promise((done) => setTimeout(done, 20));
    order.push("first");
    return 1;
  });
  const second = jobs.submit("fast", async () => {
    order.push("second");
    throw new TypeError("no");
  });
  check("a job is pending the moment it is submitted", jobs.get(first).state === "pending");
  await jobs.idle();
  check("jobs run one at a time, in the order submitted", order.join() === "first,second");
  check("a finished job keeps its value", jobs.get(first).state === "success" && jobs.get(first).value === 1);
  check(
    "a job that throws is a failure with the error's name",
    jobs.get(second).state === "failure" && jobs.get(second).error.name === "TypeError"
  );
  check("an id nobody submitted is not a job", jobs.get("nobody") === null);
}

// -- the dispatcher, alone ---------------------------------------------------------
{
  const missing = [];
  const { dispatch } = makeDispatcher(
    [
      { method: "GET", path: "/api/thing/:id", handle: ({ params, query }) => ({ id: params.id, q: query.q }) },
      { method: "POST", path: "/api/thing", handle: ({ body }) => ({ status: 201, body }) },
    ],
    { missing: (call) => missing.push(call) }
  );
  const got = await dispatch({ url: "/api/thing/a%2Fb/?q=1" });
  check("a route's parameters and query arrive decoded", got.status === 200 && got.body.id === "a/b" && got.body.q === "1");
  const made = await dispatch({ method: "post", url: "/api/thing", body: { x: 1 } });
  check("a handler may choose its status", made.status === 201 && made.body.x === 1);
  const none = await dispatch({ url: "/api/other" });
  check(
    "a path nothing answers is a 501 that names it, and is counted",
    none.status === 501 && none.body.detail.includes("GET /api/other") && missing.length === 1
  );
}

// -- the state file, alone ---------------------------------------------------------
{
  let n = 0;
  const a = makeStore({ datasets: { d: { sha256: "x", schema: 1 } }, newId: () => `a${++n}` });
  a.upsert("t", "k", { v: 1 });
  a.upsert("t", "k", { v: 2 });
  a.upsert("t", "gone", 1);
  a.delete("t", "gone");
  const text = a.save();
  const { store: b } = loadStore(text);
  check("a saved store loads to the same rows", b.get("t", "k").v === 2 && b.get("t", "gone") === undefined && b.keys("t").join() === "k");
  const ops = JSON.parse(text).ops;
  const forwards = makeStore();
  const backwards = makeStore();
  for (const op of ops) forwards.apply(op);
  for (const op of [...ops].reverse()) backwards.apply(op);
  check("operations applied in either order leave the same rows", forwards.save() === backwards.save());
  const other = JSON.stringify({ ...JSON.parse(text), version: 2 });
  check("a file of another version is refused", (await raises(Unreadable, () => loadStore(other))).includes("version 2"));
  check("a file that is something else is refused", (await raises(Unreadable, () => loadStore("{}"))).includes("not a state file"));
  check(
    "a dataset of another schema is refused",
    (await raises(Unreadable, () => loadStore(text, { expect: { datasets: { d: { sha256: "x", schema: 2 } } } }))).includes("schema")
  );
  const { stale } = loadStore(text, { expect: { datasets: { d: { sha256: "y", schema: 1 } } } });
  check("a dataset of other content is reported, not refused", stale.join() === "d");
}

// -- the gateway over the runtime --------------------------------------------------
const model = "bkms_metabolic";
const runtime = await loadRuntime(dirs, { model });
const channel = new MessageChannel();
let searches = 0;
serve(channel.port1, {
  async search(planner, target, options, expandOptions) {
    searches += 1;
    const { text, request, expansions, expansionTexts, rounds, replayMs } = await runtime.search(
      planner, target, options, expandOptions
    );
    return { text, request, expansions, expansionTexts, rounds, replayMs };
  },
  replay: (planner, requestText) => runtime.planners[planner].replay(requestText),
});
const remote = client(channel.port2);
const store = makeStore({ build: { versions: runtime.versions }, datasets: runtime.datasets });
const jobs = makeJobs();
const gateway = makeGateway({
  runtime: { search: (...args) => remote.call("search", ...args), replay: (...args) => remote.call("replay", ...args) },
  store,
  jobs,
  model,
});

// Upstream's `MCTSInput` as `verify/askcos_verify/endtoend.py` sends it.
const body = (budget) => ({
  smiles: "CC(=O)Oc1ccccc1C(=O)O",
  expand_one_options: {
    template_max_count: 100,
    template_max_cum_prob: 0.995,
    retro_backend_options: [
      { retro_backend: "template_relevance", retro_model_name: model, max_num_templates: 100, max_cum_prob: 0.995 },
    ],
    use_fast_filter: true,
    filter_threshold: 0.75,
    retro_rerank_backend: "relevance_heuristic",
    cluster_precursors: false,
    return_reacting_atoms: false,
  },
  build_tree_options: {
    max_depth: 5,
    max_branching: 25,
    max_trees: 500,
    return_first: false,
    custom_buyables: [],
    exploration_weight: 1.0,
    max_iterations: budget,
    expansion_time: 1000000000,
    buyable_logic: "and",
  },
  enumerate_paths_options: {
    sorting_metric: "plausibility",
    validate_paths: true,
    max_paths: 200,
    score_trees: false,
    cluster_trees: false,
    path_format: "json",
    json_format: "nodelink",
  },
});

const submitted = await gateway.dispatch({ method: "POST", url: "/api/tree-search/mcts/call-async", body: body(3) });
check("call-async answers with a task id at once", submitted.status === 200 && typeof submitted.body === "string");
const early = await gateway.dispatch({ url: `/api/legacy/celery/task/${submitted.body}/` });
check(
  "a task not finished is not complete",
  early.status === 200 && early.body.complete === false && ["PENDING", "STARTED"].includes(early.body.state),
  early.body.state
);
await jobs.idle();
const polled = await gateway.dispatch({ url: `/api/legacy/celery/task/${submitted.body}/` });
const result = polled.body.output?.result;
check(
  "polling a finished search gives upstream's response",
  polled.body.state === "SUCCESS" && polled.body.complete === true && polled.body.percent === 1 &&
    polled.body.output.status_code === 200 && result.stats.total_iterations === 3 && result.version === 2 &&
    Array.isArray(result.uds.pathways),
  `${result?.stats.total_chemicals} chemical(s), ${result?.uds.pathways.length} route(s)`
);
const stranger = await gateway.dispatch({ url: "/api/legacy/celery/task/never-submitted/" });
check("an id nobody submitted is pending, as Celery says", stranger.body.state === "PENDING");

const before = searches;
const again = await gateway.dispatch({ method: "POST", url: "/api/tree-search/mcts/call-sync", body: body(3) });
check(
  "the same search again is replayed from the store, with no live search",
  searches === before && again.status === 200 && canonical(again.body) === canonical(polled.body.output)
);

const star = { ...body(3) };
star.build_tree_options = { ...star.build_tree_options };
delete star.build_tree_options.exploration_weight;
const starred = await gateway.dispatch({ method: "POST", url: "/api/tree-search/retro-star/call-sync", body: star });
check(
  "Retro* answers on its own path",
  starred.status === 200 && starred.body.status_code === 200 && starred.body.result.stats.total_iterations === 3,
  starred.body.message
);

const clocked = body(3);
delete clocked.build_tree_options.max_iterations;
const unbounded = await gateway.dispatch({ method: "POST", url: "/api/tree-search/mcts/call-async", body: clocked });
check(
  "a search bounded only by the clock is refused at the door",
  unbounded.status === 422 && unbounded.body.detail.includes("max_iterations"),
  unbounded.body.detail
);
const odd = body(3);
odd.build_tree_options.max_ppg_logic = "and";
const refused = await gateway.dispatch({ method: "POST", url: "/api/tree-search/mcts/call-async", body: odd });
check("an option this build does not implement is refused by name", refused.status === 422 && refused.body.detail.includes("max_ppg_logic"));
const unknown = body(3);
unknown.build_tree_options.something_new = 1;
const unread = await gateway.dispatch({ method: "POST", url: "/api/tree-search/mcts/call-async", body: unknown });
check("an option this build has never heard of is refused by name", unread.status === 422 && unread.body.detail.includes("something_new"));
const elsewhere = await gateway.dispatch({ url: "/api/buyables/?q=CCO" });
check("an unported path says so", elsewhere.status === 501 && gateway.missing.length === 1, elsewhere.body.detail);

// -- the state file, replayed with no service ---------------------------------------
const saved = store.save();
const tabDigest = await digestOf(rowsOf(store));
const { store: loaded, stale } = loadStore(saved, { expect: { datasets: runtime.datasets } });
check("the file loads against the datasets that made it", stale.length === 0);
const modules = await assembleModules(nodeIo(dirs), ["expand_one", "mcts", "retro_star"]);
const crates = { planners: plannersOf(modules), expandOne: modules.expand_one };
const replayed = await replayStore(loaded, crates);
check(
  "the saved file replays, crates only, to the digest the gateway held",
  replayed.problems.length === 0 && replayed.digest === tabDigest,
  `${loaded.keys("searches").length} search(es), ${loaded.keys("expansions").length} expansion(s), ` +
    `${(saved.length / 1e6).toFixed(2)} MB; ${replayed.problems[0] ?? replayed.digest}`
);

// Teeth: a file whose recording was changed must not replay to the same name.
{
  const file = JSON.parse(saved);
  const op = file.ops.find((one) => one.table === "searches" && one.value.planner === "mcts");
  const told = op.value.request.recording.expansions;
  const first = Object.keys(told).find((smiles) => told[smiles].length > 0);
  told[first][0].reaction_properties.plausibility = 0.123;
  const { store: bent } = loadStore(JSON.stringify(file));
  const judged = await replayStore(bent, crates);
  check(
    "a recording changed after saving does not replay to the saved digest",
    judged.problems.length > 0 && judged.digest !== tabDigest,
    judged.problems[0]
  );
}

runtime.close();
channel.port1.close();
channel.port2.close();
if (failures.length) {
  console.error(`gateway: ${failures.length} check(s) failed`);
  process.exit(1);
}
console.log("gateway: all checks passed");
