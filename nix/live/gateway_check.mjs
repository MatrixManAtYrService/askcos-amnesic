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
let expansions = 0;
serve(channel.port1, {
  async search(planner, target, options, expandOptions, seconds = null) {
    searches += 1;
    const { text, request, expansions, expansionTexts, rounds, replayMs, clock = null } = await runtime.search(
      planner, target, options, expandOptions, seconds
    );
    return { text, request, expansions, expansionTexts, rounds, replayMs, clock };
  },
  replay: (planner, requestText) => runtime.planners[planner].replay(requestText),
  chemistry: (op, ...args) => runtime.gateway.chemistry(op, ...args),
  sources: () => runtime.gateway.sources(),
  precedents: (...args) => runtime.gateway.precedents(...args),
  scscores: (list) => runtime.gateway.scscores(list),
  priced: (list) => runtime.gateway.priced(list),
  async expand(smiles, options) {
    expansions += 1;
    const { answer, text, request, rounds } = await runtime.expand(smiles, options);
    return { answer, text, request, rounds };
  },
  replayExpansion: (requestText) => runtime.modules.expand_one.expandRecorded(requestText),
});
const remote = client(channel.port2);
const store = makeStore({ build: { versions: runtime.versions }, datasets: runtime.datasets });
const jobs = makeJobs();
// The atom mapper: in the process here, where a page has it in a worker of
// its own, and not chosen until a check below allows it.
const mapping = { allowed: false, loads: 0, held: null };
const { loadMapper, makeMapper } = await at("web/runtime/mapper.mjs");
const mapper = makeMapper({
  async mapper({ load = true } = {}) {
    if (!mapping.allowed) {
      const { Refused } = await at("amnesic/dispatch.mjs");
      throw new Refused(422, "the module atom_map_rxnmapper was not chosen for this session");
    }
    if (!load) return null;
    return mapping.held ??= (mapping.loads++, loadMapper(nodeIo(dirs)));
  },
});
const gateway = makeGateway({
  runtime: {
    search: (...args) => remote.call("search", ...args),
    replay: (...args) => remote.call("replay", ...args),
    expand: (...args) => remote.call("expand", ...args),
    replayExpansion: (...args) => remote.call("replayExpansion", ...args),
    scscores: (...args) => remote.call("scscores", ...args),
    priced: (...args) => remote.call("priced", ...args),
    chemistry: (...args) => remote.call("chemistry", ...args),
    sources: () => remote.call("sources"),
    precedents: (...args) => remote.call("precedents", ...args),
  },
  store,
  jobs,
  models: [model],
  mapper,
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
const unsaid = await gateway.dispatch({ method: "POST", url: "/api/tree-search/retro-star/call-sync", body: star });
check(
  "Retro* with the value network left to upstream's default, which is on, is refused",
  unsaid.status === 422 && unsaid.body.detail.includes("use_value_network"),
  unsaid.body.detail
);
star.build_tree_options.use_value_network = false;
const starred = await gateway.dispatch({ method: "POST", url: "/api/tree-search/retro-star/call-sync", body: star });
check(
  "Retro* answers on its own path",
  starred.status === 200 && starred.body.status_code === 200 && starred.body.result.stats.total_iterations === 3,
  starred.body.message
);

// By the clock: a search with no count runs until its `expansion_time` is
// spent, and is kept as the count it reached, so it replays.
const clocked = body(3);
delete clocked.build_tree_options.max_iterations;
clocked.build_tree_options.expansion_time = 0.05;
const timed = await gateway.dispatch({ method: "POST", url: "/api/tree-search/mcts/call-sync", body: clocked });
const timedRow = store.keys("searches").map((key) => store.get("searches", key)).find((row) => row.clock);
check(
  "a search bounded only by the clock runs, and is kept as the count it reached",
  timed.status === 200 && timed.body.status_code === 200 && timedRow?.clock.seconds === 0.05 &&
    timedRow.clock.iterations >= 1 && timedRow.request.options.max_iterations >= timedRow.clock.iterations &&
    timed.body.result.stats.total_iterations === timedRow.clock.iterations,
  JSON.stringify(timedRow?.clock ?? timed.body)
);
const timedAgain = await gateway.dispatch({ method: "POST", url: "/api/tree-search/mcts/call-sync", body: clocked });
check(
  "asked again, it is that search replayed and not another run of the clock",
  canonical(timedAgain.body.result?.uds?.graph) === canonical(timed.body.result?.uds?.graph) &&
    store.keys("searches").map((key) => store.get("searches", key)).filter((row) => row.clock).length === 1
);
const never = body(3);
delete never.build_tree_options.max_iterations;
never.build_tree_options.expansion_time = 0;
const unbounded = await gateway.dispatch({ method: "POST", url: "/api/tree-search/mcts/call-sync", body: never });
check("a clock of nothing is refused by name", unbounded.status === 422 && unbounded.body.detail.includes("expansion_time"), unbounded.body.detail);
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

// -- what the frontend asks around a search ------------------------------------------
{
  const get = (url) => gateway.dispatch({ url });
  const post = (url, sent) => gateway.dispatch({ method: "POST", url, body: sent });

  // The body upstream's Tree Builder posts, with its defaults: reacting atoms
  // asked for, an empty attribute filter, retrosim's fields on every backend.
  const asked = () => {
    const one = { backend: "mcts", description: "aspirin", run_async: false, ...body(3) };
    one.expand_one_options.return_reacting_atoms = true;
    Object.assign(one.expand_one_options.retro_backend_options[0], { attribute_filter: [], threshold: 0.3 });
    return one;
  };
  const elsewhereModel = asked();
  elsewhereModel.expand_one_options.retro_backend_options[0].retro_model_name = "reaxys";
  const noModel = await post("/api/tree-search/controller/call-async", elsewhereModel);
  check(
    "a template set this build does not hold is refused by name, and no result is filed",
    noModel.status === 422 && noModel.body.detail.includes("reaxys") && (await get("/api/results/list")).body.length === 0,
    noModel.body.detail
  );

  const before = searches;
  const task = await post("/api/tree-search/controller/call-async", asked());
  check("the controller answers with a task id", task.status === 200 && typeof task.body === "string", JSON.stringify(task.body));
  const filed = (await get("/api/results/list")).body;
  check(
    "a result is filed before the search runs, its result and settings null in the list as upstream's are",
    filed.length === 1 && ["pending", "started"].includes(filed[0].result_state) && filed[0].target_smiles === body(3).smiles &&
      filed[0].description === "aspirin" && filed[0].result === null && filed[0].settings === null && filed[0].user === "guest",
    filed[0]?.result_state
  );
  const id = filed[0].result_id;
  const early = await get(`/api/results/retrieve?result_id=${id}`);
  check("a result not finished is a 409", early.status === 409, early.body.detail);
  await jobs.idle();
  const done = (await get(`/api/legacy/celery/task/${task.body}/`)).body;
  check(
    "the finished task names the result, and the search came from the store",
    done.complete === true && done.output.result.result_id === id && searches === before,
    done.message
  );
  const listed = (await get("/api/results/list")).body[0];
  check(
    "the filed result is complete and counts its routes",
    listed.result_state === "completed" && listed.num_trees === result.uds.pathways.length,
    `${listed.num_trees} route(s)`
  );

  const kept = await get(`/api/results/retrieve?result_id=${id}`);
  const uds = kept.body.result?.uds;
  check(
    "the result read back is the search's, replayed, with its settings",
    kept.status === 200 && kept.body.result.result_id === id && kept.body.settings.build_tree_options.max_iterations === 3 &&
      canonical(uds.pathways) === canonical(result.uds.pathways) && canonical(uds.graph) === canonical(result.uds.graph),
    kept.body.detail
  );
  const chemicals = Object.values(uds.node_dict).filter((node) => node.type === "chemical");
  check(
    "every chemical read back has a molecular weight",
    chemicals.length > 0 && chemicals.every((node) => typeof node.molwt === "number" && node.molwt > 0),
    `${chemicals.length} chemical(s)`
  );
  // A target the fixture catalogue can make, so that there is a route: ethyl
  // acetate, from the ethanol and the acetic acid it holds.
  const ester = asked();
  ester.smiles = "CCOC(C)=O";
  ester.backend = "retro_star";
  ester.build_tree_options.use_value_network = false;
  delete ester.build_tree_options.exploration_weight;
  const esterTask = await post("/api/tree-search/controller/call-async", ester);
  await jobs.idle();
  const esterId = (await get(`/api/legacy/celery/task/${esterTask.body}/`)).body.output?.result?.result_id;
  const made = (await get(`/api/results/retrieve?result_id=${esterId}`)).body.result?.uds;
  check("Retro* through the controller finds ethyl acetate a route", (made?.pathways.length ?? 0) > 0, `${made?.pathways.length} route(s)`);

  // One route's figures, worked out here from the node dictionary alone.
  const route = made.pathways[0];
  const told = made.pathways_properties[0];
  const at = (uuid) => made.node_dict[made.uuid2smiles[uuid]];
  const ids = [...new Set(route.flatMap((edge) => [edge.source, edge.target]))];
  const reactions = ids.map(at).filter((node) => node.type === "reaction");
  const sources = new Set(route.map((edge) => edge.source));
  const targets = new Set(route.map((edge) => edge.target));
  const leaves = ids.filter((one) => !sources.has(one)).map(at);
  const root = at(ids.find((one) => !targets.has(one)));
  const near = (a, b) => Math.abs(a - b) <= 1e-12 * Math.max(1, Math.abs(b));
  check(
    "a route's figures are its reactions' and its leaves'",
    told.num_reactions === reactions.length &&
      near(told.min_plausibility, Math.min(...reactions.map((r) => r.plausibility))) &&
      near(told.avg_score, reactions.reduce((sum, r) => sum + r.rxn_score_from_model, 0) / reactions.length) &&
      near(told.atom_economy, root.molwt / leaves.reduce((sum, leaf) => sum + leaf.molwt, 0)) &&
      told.depth >= 1 && told.depth <= reactions.length && typeof told.first_step_score === "number" &&
      near(told.precursor_cost, leaves.reduce((sum, leaf) => sum + leaf.purchase_price, 0)),
    JSON.stringify(told)
  );

  // The Interactive Path Planner's "One Step", with the body it posts.
  const step = (smiles, more = {}) => ({
    smiles,
    ...asked().expand_one_options,
    template_max_count: undefined,
    template_max_cum_prob: undefined,
    filter_threshold: undefined,
    fast_filter_threshold: 0.75,
    return_reacting_atoms: false,
    banned_chemicals: [],
    banned_reactions: [],
    ...more,
  });
  const clean = (one) => JSON.parse(JSON.stringify(one));
  const mapped = await post("/api/tree-search/expand-one/call-async", clean(step("CCOC(C)=O", { return_reacting_atoms: true })));
  check(
    "one step with reacting atoms, where the atom mapper was not chosen, is refused at the door by the module's name",
    mapped.status === 422 && mapped.body.detail.includes("atom_map_rxnmapper") && mapping.loads === 0,
    mapped.body.detail
  );
  const otherMapper = await post("/api/tree-search/expand-one/call-async",
    clean(step("CCOC(C)=O", { return_reacting_atoms: true, atom_map_backend: "wln" })));
  check("and with a mapper that is not in this build, by that mapper's name",
    otherMapper.status === 501 && otherMapper.body.detail.includes("wln"), otherMapper.body.detail);
  const livedBefore = expansions;
  const stepped = await post("/api/tree-search/expand-one/call-sync", clean(step("CCOC(C)=O")));
  const precursors = stepped.body.result ?? [];
  check(
    "one step answers in upstream's shape, from the recording a search already made",
    stepped.status === 200 && stepped.body.status_code === 200 && precursors.length > 0 && expansions === livedBefore &&
      precursors.some((one) => one.outcome === "CC(=O)O.CCO") && precursors[0].precursor_rank === 1 &&
      typeof precursors[0].reaction_properties.plausibility === "number",
    `${precursors.length} precursor set(s)`
  );
  const fresh = await post("/api/tree-search/expand-one/call-async", clean(step("CCCCOC(C)=O")));
  await jobs.idle();
  const freshDone = (await get(`/api/legacy/celery/task/${fresh.body}/`)).body;
  check(
    "one step on a molecule no search has met runs live, as a task",
    freshDone.complete === true && expansions === livedBefore + 1 && Array.isArray(freshDone.output.result) &&
      store.keys("expansions").length > 0,
    `${freshDone.output?.result?.length} precursor set(s)`
  );

  // The atom mapper, chosen: one step is answered with each precursor
  // mapped against the target and the target's atoms that change, which is
  // what upstream's frontend asks of every one step. The expansion is the
  // one a search already made; only the mapping is new.
  {
  mapping.allowed = true;
  const livedMapped = expansions;
  const atoms = await post("/api/tree-search/expand-one/call-sync", clean(step("CCOC(C)=O", { return_reacting_atoms: true })));
  const ester = (atoms.body.result ?? []).find((one) => one.outcome === "CC(=O)O.CCO")?.reaction_properties;
  const numbered = (smiles) => [...(smiles ?? "").matchAll(/:(\d+)\]/g)].map((found) => Number(found[1])).sort((a, b) => a - b);
  check(
    "one step with reacting atoms says, for each precursor, the reaction mapped and the target's atoms that change",
    atoms.status === 200 && atoms.body.status_code === 200 && atoms.body.result.length === precursors.length &&
      expansions === livedMapped && mapping.loads === 1 &&
      atoms.body.result.every((one) => Array.isArray(one.reaction_properties.reacting_atoms)) &&
      // Ethyl acetate from acetic acid and ethanol: the ester oxygen and the
      // carbonyl carbon, as the target was written (C C O C(C)=O: atoms 3 and 4).
      JSON.stringify(ester?.reacting_atoms.slice().sort()) === "[3,4]" &&
      JSON.stringify(numbered(ester?.mapped_smiles.split(">>")[1])) === "[1,2,3,4,5,6]",
    JSON.stringify(ester)
  );
  const unasked = await post("/api/tree-search/expand-one/call-sync", clean(step("CCOC(C)=O")));
  check("and asked without them, it is what it was: nothing mapped",
    unasked.body.result.every((one) => one.reaction_properties.mapped_smiles === "" && one.reaction_properties.reacting_atoms.length === 0));
  const asTask = await post("/api/tree-search/expand-one/call-async", clean(step("CCOC(C)=O", { return_reacting_atoms: undefined })));
  await jobs.idle();
  const asTaskDone = (await get(`/api/legacy/celery/task/${asTask.body}/`)).body;
  check("a request that does not say has asked for them, as upstream's default is",
    asTaskDone.complete === true && asTaskDone.output.result.some((one) => one.reaction_properties.reacting_atoms.length > 0));

  // The mapper's own routes.
  const reaction = "CC(=O)O.CCO>>CCOC(C)=O";
  const viaController = await post("/api/atom-map/controller/call-sync", { smiles: [reaction, "not a reaction"] });
  check("the atom mapping controller answers a mapped reaction for each, and null for what cannot be mapped",
    viaController.status === 200 && viaController.body.status_code === 200 && viaController.body.result[1] === null &&
      JSON.stringify(numbered(viaController.body.result[0].split(">>")[1])) === "[1,2,3,4,5,6]",
    JSON.stringify(viaController.body));
  const viaWrapper = await post("/api/atom-map/rxnmapper/call-sync", { smiles: [reaction] });
  check("the wrapper under it answers the confidence as well",
    viaWrapper.body.result?.[0]?.mapped_rxn === viaController.body.result[0] &&
      viaWrapper.body.result[0].confidence > 0.5 && viaWrapper.body.result[0].confidence <= 1,
    JSON.stringify(viaWrapper.body));
  const nothingMapped = await post("/api/atom-map/rxnmapper/call-sync", { smiles: ["not a reaction"] });
  check("nothing mapped is an answer that says it failed", nothingMapped.status === 200 && nothingMapped.body.status_code === 500 && nothingMapped.body.result === null);
  for (const [what, path, sent, status] of [
    ["nothing mapped, through the controller", "/api/atom-map/call-sync", { smiles: ["not a reaction"] }, 500],
    ["a mapper that is not in this build", "/api/atom-map/controller/call-sync", { smiles: [reaction], backend: "indigo" }, 501],
    ["a backend there is none of", "/api/atom-map/controller/call-sync", { smiles: [reaction], backend: "other" }, 422],
    ["a backend said to the wrapper", "/api/atom-map/rxnmapper/call-sync", { smiles: [reaction], backend: "rxnmapper" }, 422],
    ["no reactions said", "/api/atom-map/controller/call-sync", {}, 422],
    ["fragment bonds, which this build does not read", "/api/atom-map/controller/call-sync", { smiles: ["[Na+]~[Cl-]>>[Na+].[Cl-]"] }, 501],
  ]) {
    const answer = await post(path, sent);
    check(`${what} is a ${status}`, answer.status === status, `${answer.status} ${JSON.stringify(answer.body).slice(0, 160)}`);
  }
  check("the mapper was loaded once", mapping.loads === 1);
  }

  // What the planner asks about each molecule it puts on the canvas.
  const scored = await post("/api/scscore/batch/call-sync", { smiles: ["CCO", "CCO.c1ccccc1"] });
  check(
    "a batch of SCScores is one a SMILES, a mixture taking its highest",
    scored.status === 200 && scored.body.status_code === 200 && scored.body.result.CCO >= 1 &&
      scored.body.result["CCO.c1ccccc1"] >= scored.body.result.CCO,
    JSON.stringify(scored.body.result)
  );
  const bought = await post("/api/buyables/lookup", { smiles: ["OCC", "CCOC(C)=O"] });
  check(
    "a buyables lookup answers for what the catalogue holds, by its canonical name, and omits the rest",
    bought.status === 200 && bought.body.result.CCO?.ppg > 0 && !("CCOC(C)=O" in bought.body.result) &&
      bought.body.query.smiles.length === 2,
    JSON.stringify(bought.body.result)
  );
  const sourced = await post("/api/buyables/lookup", { smiles: ["CCO"], source: ["SA"] });
  check("a buyables lookup narrowed to a source is refused by name", sourced.status === 422, sourced.body.detail);
  // BKMS's counts are here. Upstream's rows name that corpus `bkms`, and
  // the frontend asks by the template set's name, `bkms_metabolic`, which
  // no row carries: asked so, upstream's historian counts nothing, and so
  // does this.
  const counted = async (extra) => (await post("/api/historian/lookup-smiles-list/", { smiles_list: ["OCC", "C(("], ...extra })).body;
  const [every, named, asFrontend] = [await counted({}), await counted({ template_sets: ["bkms"] }), await counted({ template_sets: [model] })];
  check(
    "the historian counts a chemical in every corpus held, by its canonical name, and zero for what it cannot read",
    every.OCC?.as_reactant === 7 && every.OCC?.as_product === 3 && every["C(("]?.as_reactant === 0,
    JSON.stringify(every)
  );
  check(
    "asked for a corpus it counts in that one, and by a name no row carries it counts nothing",
    named.OCC?.as_reactant === 7 && asFrontend.OCC?.as_reactant === 0 && asFrontend.OCC?.as_product === 0,
    JSON.stringify({ named, asFrontend })
  );

  const valid = await post("/api/rdkit/validate/", { smiles: "CCO" });
  const invalid = await post("/api/rdkit/validate/", { smiles: "C((" });
  check(
    "validate tells a molecule from text",
    valid.body.correct_syntax === true && valid.body.valid_chem_name === true && invalid.body.correct_syntax === false
  );
  const spelled = await post("/api/rdkit/canonicalize/", { smiles: "OCC" });
  const reaction = await post("/api/rdkit/canonicalize/", { smiles: "OCC.OC(C)=O>>CC(=O)OCC" });
  const unspelled = await post("/api/rdkit/canonicalize/", { smiles: "C((" });
  check(
    "canonicalize spells a molecule and a reaction, and says when it cannot",
    spelled.body.smiles === "CCO" && spelled.body.type === "mol" && reaction.body.type === "rxn" &&
      reaction.body.smiles === "CC(=O)O.CCO>>CCOC(C)=O" && unspelled.status === 500,
    reaction.body.smiles
  );
  const drawn = await get(`/api/draw/?smiles=${encodeURIComponent("CC(=O)Oc1ccccc1C(=O)O")}&transparent=true`);
  const drawnReaction = await get(`/api/draw/?smiles=${encodeURIComponent("CCO.CC(=O)O>>CCOC(C)=O")}`);
  const undrawn = await get(`/api/draw/?smiles=${encodeURIComponent("C((")}`);
  check(
    "a structure and a reaction are drawn as SVG, and text that is neither is a 400",
    drawn.status === 200 && drawn.type === "image/svg+xml" && drawn.body.includes("<svg") &&
      drawnReaction.status === 200 && drawnReaction.body.includes("<svg") && undrawn.status === 400,
    `${drawn.body.length} and ${drawnReaction.body?.length} characters`
  );
  const sets = (await get("/api/template/sets/")).body;
  const from = (await get("/api/buyables/sources")).body;
  const status = (await get("/api/admin/get-backend-status")).body;
  check(
    "the settings panel is told this build's template set, sources and modules",
    sets.template_sets.join() === model && Array.isArray(from.sources) && from.sources.length > 0 &&
      status.modules.some((one) => one.name === "retro_template_relevance" && one.ready && one.available_model_names.join() === model),
    `sources: ${from.sources.join(", ")}`
  );
  const me = (await get("/api/user/get-current-user")).body;
  check("whoever asks is the guest", me.username === "guest" && me.is_superuser === false);

  const gone = await gateway.dispatch({ method: "DELETE", url: `/api/results/destroy?result_id=${id}` });
  const twice = await gateway.dispatch({ method: "DELETE", url: `/api/results/destroy?result_id=${id}` });
  check(
    "a result deleted is gone, and its recording is not",
    gone.body.success === true && twice.status === 500 && (await get("/api/results/list")).body.length === 1 &&
      (await get(`/api/results/retrieve?result_id=${id}`)).status === 404 && store.keys("searches").length > 0
  );
}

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

// -- reaction conditions --------------------------------------------------------------
// The condition recommender's two routes, over the real model: in the
// process here, where a page has it in a worker of its own.
{
  const { conditionRoutes, loadRecommender, makeConditions } = await at("web/runtime/context.mjs");
  const { taskView } = await at("web/runtime/gateway.mjs");
  let loads = 0;
  let allowed = false;
  let held = null;
  const conditions = makeConditions({
    async model({ load = true } = {}) {
      if (!allowed) throw new (await at("amnesic/dispatch.mjs")).Refused(422, "the module was not chosen");
      if (!load) return null;
      held ??= await (loads++, loadRecommender(nodeIo(dirs)));
      return {
        params: held.params,
        uncleaned: (...args) => held.recommender.uncleaned(...args),
        cleaned: (...args) => held.recommender.cleaned(...args),
      };
    },
    bitsOf: async (smiles, params) => runtime.gateway.reactionBits(smiles, params),
  });
  const jobs = makeJobs();
  const gate = makeDispatcher(conditionRoutes({ conditions, jobs }));
  const post = (path, body) => gate.dispatch({ method: "POST", url: `/api/context-recommender/v1/${path}`, body });
  const suzuki = "OB(O)c1ccccc1.Brc1ccc(C)cc1>>Cc1ccc(-c2ccccc2)cc1";

  const shut = await post("condition-uncleaned/call-async", { smiles: suzuki });
  check("a module that was not chosen is refused at the door, and is not loaded",
    shut.status === 422 && /not chosen/.test(shut.body.detail) && loads === 0 && jobs.list().length === 0);
  allowed = true;

  const asked = await post("condition-uncleaned/call-sync", { smiles: suzuki });
  const result = asked.body?.result;
  check("conditions are answered as upstream's wrapper answers: ten, each of six, and a score each",
    asked.status === 200 && asked.body.status_code === 200 && asked.body.message === "" &&
      result.conditions.length === 10 && result.scores.length === 10 &&
      result.conditions.every((one) => one.length === 6 && typeof one[0] === "number" && typeof one[5] === "boolean"),
    JSON.stringify(result?.conditions?.[0]));
  check("the scores fall, and are probabilities",
    result.scores.every((score, i) => score > 0 && score < 1 && (i === 0 || score < result.scores[i - 1])));
  check("a Suzuki coupling's first condition is a carbonate in water and an alcohol",
    result.conditions[0][1] === "CCO.O" && result.conditions[0][2] === "O=C([O-])[O-].[K+]",
    JSON.stringify(result.conditions[0]));

  const mapped = await post("condition-uncleaned/call-sync",
    { smiles: "O[B:9](O)[c:1]1ccccc1.Br[c:2]1ccc(C)cc1>CCO>Cc1cc[c:2](-[c:1]2ccccc2)cc1" });
  check("atom maps and agents change nothing",
    canonical(mapped.body?.result) === canonical(result));

  const spelled = await post("condition-uncleaned/call-sync", { smiles: suzuki, nConditions: 3, withSmiles: true, returnScores: false });
  check("the fields may be spelled in camelCase; without scores, scores is null",
    spelled.status === 200 && spelled.body.result.conditions.length === 3 && spelled.body.result.scores === null);
  const but = await post("condition-uncleaned/call-sync", { smiles: suzuki, n_conditions: -1 });
  check("the count is a slice, taken of the conditions twice: -1 is sixteen of them and seventeen scores",
    but.body?.result?.conditions?.length === 16 && but.body?.result?.scores?.length === 17);

  const cleaned = await post("condition-cleaned/call-sync", { smiles: suzuki, reagents: [], n_conditions: 4 });
  check("the cleaned route answers the same conditions as lists of four",
    cleaned.status === 200 && cleaned.body.result.length === 4 &&
      cleaned.body.result.every((one, i) => one.length === 4 && canonical(one) === canonical(result.conditions[i].slice(0, 4))));
  const bare = await post("condition-cleaned/call-sync", { smiles: suzuki });
  check("the cleaned route requires reagents, which it does not read", bare.status === 422 && /reagents/.test(bare.body.detail));
  const extra = await post("condition-uncleaned/call-sync", { smiles: suzuki, reagents: [] });
  check("a field the route does not have is refused", extra.status === 422 && /reagents/.test(extra.body.detail));

  for (const [what, smiles] of [["no reaction", "CCO"], ["unreadable reactants", "C((.OCC>>CCOC(C)=O"], ["an unreadable product", "CC(=O)O.OCC>>c1ccccc"]]) {
    const failed = await post("condition-uncleaned/call-sync", { smiles });
    check(`${what} fails as upstream's route does, and says why`, failed.status === 500 && /upstream's route fails/.test(failed.body.detail), failed.body.detail);
  }

  const submitted = await post("condition-uncleaned/call-async", { smiles: suzuki, n_conditions: 2 });
  await jobs.idle();
  const task = taskView(submitted.body, jobs.get(submitted.body));
  check("asked as a task, the answer is the task's output",
    typeof submitted.body === "string" && task.status === 200 && task.body.complete &&
      task.body.output.status_code === 200 && task.body.output.result.conditions.length === 2);
  const doomed = await post("condition-uncleaned/call-async", { smiles: "CCO" });
  await jobs.idle();
  const view = taskView(doomed.body, jobs.get(doomed.body));
  check("a reaction that is not one is a task that failed", doomed.status === 200 && view.status === 500 && view.body.failed);
  check("the model was loaded once", loads === 1);
}

// -- forward prediction ---------------------------------------------------------------
// The forward controller's routes and the wrapper's under it, over the real
// predictor: in the process here, where a page has it in a worker of its
// own. And the fast filter's own route, which the same tab asks.
{
  const { filterRoutes, forwardRoutes, loadPredictor, makeForward } = await at("web/runtime/forward.mjs");
  const { taskView } = await at("web/runtime/gateway.mjs");
  const { Refused } = await at("amnesic/dispatch.mjs");
  let loads = 0;
  let allowed = false;
  let held = null;
  const forward = makeForward({
    async predictor({ load = true } = {}) {
      if (!allowed) throw new Refused(422, "the module was not chosen");
      if (!load) return null;
      held ??= await (loads++, loadPredictor(nodeIo(dirs)));
      return { predict: async (...args) => held.predict(...args) };
    },
    weigh: async (smiles) => runtime.gateway.chemistry("exactMolWt", smiles),
  });
  const jobs = makeJobs();
  const gate = makeDispatcher([
    ...forwardRoutes({ forward, jobs }),
    ...filterRoutes({ plausibility: async (...args) => runtime.plausibility(...args), jobs }),
  ]);
  const post = (path, body) => gate.dispatch({ method: "POST", url: `/api/${path}`, body });
  const amide = "CC(=O)Cl.Nc1ccc(O)cc1";

  const shut = await post("forward/controller/call-async", { smiles: [amide] });
  check("the forward predictor, not chosen, is refused at the door, and is not loaded",
    shut.status === 422 && /not chosen/.test(shut.body.detail) && loads === 0 && jobs.list().length === 0);
  const other = await post("forward/controller/call-async", { smiles: [amide], backend: "graph2smiles" });
  check("a backend that is not ported is refused by name", other.status === 501 && /graph2smiles/.test(other.body.detail));
  allowed = true;

  const asked = await post("forward/controller/call-sync", { smiles: [amide] });
  const rows = asked.body?.result?.[0] ?? [];
  check("products are answered as upstream's controller answers: a list a request, ranked, each a product with a score, a probability and a weight",
    asked.status === 200 && asked.body.status_code === 200 && asked.body.message === "" && asked.body.result.length === 1 &&
      rows.length > 5 && rows.every((one, i) => one.rank === i + 1 && typeof one.outcome === "string" &&
        typeof one.score === "number" && typeof one.prob === "number" && typeof one.mol_wt === "number"),
    JSON.stringify(rows[0]));
  check("an acid chloride and an aniline give the amide, and nearly all of the probability",
    rows[0]?.outcome === "CC(=O)Nc1ccc(O)cc1" && rows[0].prob > 0.9 && Math.abs(rows[0].mol_wt - 151.063) < 1e-2,
    JSON.stringify(rows[0]));
  check("the probabilities are of one distribution",
    Math.abs(rows.reduce((sum, one) => sum + one.prob, 0) - 1) < 1e-9 && rows.every((one, i) => i === 0 || one.prob <= rows[i - 1].prob));

  const under = await post("forward/wldn5/call-sync", { reactants: amide });
  const raw = under.body?.result?.[0] ?? [];
  check("the wrapper under it answers the same products as the service names them, with the average weight",
    under.status === 200 && raw.length === rows.length &&
      raw.every((one, i) => one.outcome.smiles === rows[i].outcome && one.outcome.template_ids.length === 0 &&
        one.outcome.num_examples === 0 && one.score === rows[i].score && one.prob === rows[i].prob) &&
      Math.abs(raw[0].mol_wt - 151.165) < 1e-2,
    JSON.stringify(raw[0]));

  const also = await post("forward/call-sync", { smiles: [amide], modelName: "uspto_500k" });
  check("the controller's other prefix, the other model and a camelCase field are read",
    also.status === 200 && also.body.result[0][0].outcome === "CC(=O)Nc1ccc(O)cc1" && also.body.result[0][0].score !== rows[0].score);

  const joined = await post("forward/controller/call-sync",
    { smiles: ["OB(O)c1ccccc1.Brc1ccc(C)cc1"], reagents: "O=C([O-])[O-].[K+].[K+]", solvent: "CCO.O" });
  check("reagents and solvent are joined on, and a Suzuki coupling couples",
    joined.status === 200 && joined.body.result[0][0].outcome === "Cc1ccc(-c2ccccc2)cc1", JSON.stringify(joined.body.result?.[0]?.[0]));

  const two = await post("forward/controller/call-sync", { smiles: [amide, "CCCCO.CCCCBr"] });
  check("two requests are two lists", two.status === 200 && two.body.result.length === 2 && two.body.result[1][0].outcome === "CCCCOCCCC");

  for (const [what, smiles] of [["unreadable reactants", "C((.OCC"], ["three atoms", "CCO"], ["nothing", ""]]) {
    const failed = await post("forward/controller/call-sync", { smiles: [smiles] });
    check(`${what} is an answer that says it failed, as upstream's is`,
      failed.status === 200 && failed.body.status_code === 500 && failed.body.result === null &&
        /^Backend error encountered in forward\/wldn5/.test(failed.body.message), JSON.stringify(failed.body).slice(0, 200));
  }
  const mixed = await post("forward/controller/call-sync", { smiles: ["CO", amide] });
  check("the last answer's status is the request's: a failure before an answer is one list",
    mixed.status === 200 && mixed.body.status_code === 200 && mixed.body.result.length === 1);
  const last = await post("forward/controller/call-sync", { smiles: [amide, "CO"] });
  check("and an answer before a failure is a failure", last.status === 200 && last.body.status_code === 500 && last.body.result === null);

  const refused = [
    ["no reactants said", "forward/controller/call-sync", { backend: "wldn5" }, 422],
    ["a field nobody reads", "forward/controller/call-sync", { smiles: [amide], contexts: [] }, 422],
    ["a backend there is none of", "forward/controller/call-sync", { smiles: [amide], backend: "wln" }, 422],
    ["a model the wrapper has no name for", "forward/wldn5/call-sync", { reactants: amide, model_name: "reaxys" }, 422],
    ["a model the controller cannot hand on", "forward/controller/call-sync", { smiles: [amide], model_name: "reaxys" }, 500],
    ["no reactants in the list", "forward/controller/call-sync", { smiles: [] }, 500],
  ];
  for (const [what, path, body, status] of refused) {
    const answer = await post(path, body);
    check(`${what} is a ${status}`, answer.status === status, `${answer.status} ${JSON.stringify(answer.body).slice(0, 160)}`);
  }

  const submitted = await post("forward/controller/call-async", { smiles: [amide] });
  await jobs.idle();
  const task = taskView(submitted.body, jobs.get(submitted.body));
  check("asked as a task, the answer is the task's output, which is what the frontend reads the products from",
    typeof submitted.body === "string" && task.status === 200 && task.body.complete &&
      task.body.output.status_code === 200 && task.body.output.result[0][0].outcome === "CC(=O)Nc1ccc(O)cc1");
  check("the predictor was loaded once", loads === 1);

  const scored = await post("fast-filter/call-sync", { smiles: [amide, "CC(=O)Nc1ccc(O)cc1"] });
  const score = scored.body?.result?.score;
  check("the fast filter's own route answers one reaction's score, as upstream's wrapper does",
    scored.status === 200 && scored.body.status_code === 200 && typeof score === "number" && score > 0.9 && score <= 1 &&
      scored.body.result.prob === score && scored.body.result.rank === 1 &&
      scored.body.result.outcome.smiles === "CC(=O)Nc1ccc(O)cc1",
    JSON.stringify(scored.body));
  const lone = await post("fast-filter/call-sync", { smiles: [amide] });
  check("one side only is an answer that says it failed", lone.status === 200 && lone.body.status_code === 500 && lone.body.result === null);
  const none = await post("fast-filter/call-sync", {});
  check("no reaction is refused", none.status === 422);
  const queued = await post("fast-filter/call-async", { smiles: [amide, "CC(=O)Nc1ccc(O)cc1"] });
  await jobs.idle();
  const filtered = taskView(queued.body, jobs.get(queued.body));
  check("asked as a task, the score is the task's output's", filtered.status === 200 && filtered.body.output.result.score === score);
}

// A task that failed says why where a refusal does, for whoever lists them.
{
  const { dispatch, calls } = makeDispatcher([
    { method: "GET", path: "/api/task", handle: () => ({ status: 500, body: { failed: true, output: "Error: it broke" } }) },
  ]);
  await dispatch({ url: "/api/task" });
  check("a failed task's reason is kept with the call", calls[0].detail === "Error: it broke");
}

runtime.close();
channel.port1.close();
channel.port2.close();
if (failures.length) {
  console.error(`gateway: ${failures.length} check(s) failed`);
  process.exit(1);
}
console.log("gateway: all checks passed");
