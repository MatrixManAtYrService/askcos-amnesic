// The gateway, in the page: upstream's `/api/` paths answered by the runtime.
//
// Upstream's frontend talks to a FastAPI gateway that hands long work to
// Celery: `call-async` answers with a task id, and the client polls
// `/api/legacy/celery/task/<id>/` until the task is done. This file is that
// conversation with no server: the routes, the translation between upstream's
// request and the planner's, and what a finished search leaves in the state
// file.
//
// Environment-neutral, like the rest of `web/runtime`. It is handed
//
//   runtime   `{ search(planner, target, options, expandOptions),
//                replay(planner, requestText) }`, both returning promises.
//              In the page that is a worker behind `amnesic/rpc.mjs`.
//   store     `amnesic/state.mjs`
//   jobs      `amnesic/jobs.mjs`
//
// The tree search is here. What a frontend asks around one (the controller,
// saved results, the lists a settings panel shows, drawings) is in
// `frontend.mjs`, and reaction conditions in `context.mjs`. Every other path
// is the dispatcher's 501, by name.
//
// # What a search leaves behind
//
// Two tables. `searches` holds, per search, the planner's complete request:
// the target, the options and the recording of everything the search was
// told. `expansions` holds the same for each expansion the search asked for.
// Each row carries the hash of the answer its recording replays to.
//
// So a state file is checkable with nothing loaded but the planners: replay
// every row and compare. And a search already in the store is answered by
// replaying it, with no model, no catalogue and no chemistry.
import { Refused, makeDispatcher } from "../../amnesic/dispatch.mjs";
import { FAILURE, PENDING, STARTED, SUCCESS } from "../../amnesic/jobs.mjs";
import { canonical, contentHash, sha256 } from "../../amnesic/digest.mjs";
import { conditionRoutes } from "./context.mjs";
import { filterRoutes, forwardRoutes } from "./forward.mjs";
import { mapperRoutes } from "./mapper.mjs";
import { upstreamResults } from "./expand.mjs";
import { frontendRoutes } from "./frontend.mjs";

export const PLANNERS = { mcts: "mcts", "retro-star": "retro_star" };

const refuse = (message) => {
  throw new Refused(422, `not in this build: ${message}`);
};

export function only(group, object, allowed) {
  for (const key of Object.keys(object)) {
    if (!allowed.includes(key)) refuse(`${group}.${key} is not an option this build reads`);
  }
}

const absent = (value) => value === undefined || value === null;

// The options of one expansion, from upstream's fields to the crate's.
// Shared by a search, whose `expand_one_options` carry them, and by
// `/api/tree-search/expand-one`, whose request is them. The two spell the
// filter's threshold differently, so it is handed in.
export function expansionOptions(expand, models, group, threshold) {
  for (const flag of ["cluster_precursors", "extract_template", "return_reacting_atoms", "selectivity_check"]) {
    if (expand[flag]) refuse(`${group}.${flag}`);
  }
  const backends = expand.retro_backend_options;
  if (!Array.isArray(backends) || backends.length === 0) {
    // Upstream's default here is its `reaxys` model at 1000 templates, which
    // this build does not have; naming a default of our own would be a guess.
    refuse("a request has to name its retro_backend_options");
  }
  const named = backends.map((backend) => {
    // `threshold` and `top_k` are read by upstream's `retrosim` backend and by
    // no other, and every request carries them.
    only("retro_backend_options", backend, [
      "retro_backend", "retro_model_name", "max_num_templates", "max_cum_prob", "attribute_filter", "threshold", "top_k",
    ]);
    if (backend.attribute_filter?.length) refuse("retro_backend_options.attribute_filter");
    for (const field of ["retro_backend", "retro_model_name", "max_num_templates", "max_cum_prob"]) {
      if (absent(backend[field])) refuse(`a retro backend has to say its ${field}`);
    }
    if (backend.retro_backend !== "template_relevance") refuse(`the retro backend ${backend.retro_backend}`);
    if (models && !models.includes(backend.retro_model_name)) {
      refuse(`the template set ${backend.retro_model_name}; this build has ${models.join(", ")}`);
    }
    if (!absent(expand.template_max_count) && expand.template_max_count !== backend.max_num_templates) {
      refuse("template_max_count differing from the backend's max_num_templates");
    }
    if (!absent(expand.template_max_cum_prob) && expand.template_max_cum_prob !== backend.max_cum_prob) {
      refuse("template_max_cum_prob differing from the backend's max_cum_prob");
    }
    return {
      retro_backend: backend.retro_backend,
      retro_model_name: backend.retro_model_name,
      max_num_templates: backend.max_num_templates,
      max_cum_prob: backend.max_cum_prob,
    };
  });
  return {
    backends: named,
    banned_chemicals: expand.banned_chemicals ?? [],
    banned_reactions: expand.banned_reactions ?? [],
    use_fast_filter: expand.use_fast_filter ?? true,
    filter_threshold: threshold ?? 0.75,
    // `None` reaches upstream's controller as its default.
    rerank: expand.retro_rerank_backend ?? "relevance_heuristic",
  };
}

// Upstream's `MCTSInput` (and Retro*'s, which shares its groups) to the
// planner's flat options and the expansion's.
//
// The rule is the port's everywhere: an option this build does not implement
// is refused by name. A default that differs from upstream's would give
// plausible routes upstream would not, and nothing on the screen would say so.
//
// `models` is the template sets this build holds; with none given, the name
// is not checked here.
export function translate(planner, body, models = null) {
  if (!body || typeof body !== "object") refuse("a search needs a JSON body");
  only("the request", body, [
    "smiles", "description", "tags", "expand_one_options", "build_tree_options",
    "enumerate_paths_options", "run_async", "result_id",
  ]);
  if (typeof body.smiles !== "string" || body.smiles === "") refuse("a search needs smiles");

  // -- one expansion ------------------------------------------------------------
  const expand = body.expand_one_options ?? {};
  only("expand_one_options", expand, [
    "template_max_count", "template_max_cum_prob", "banned_chemicals", "banned_reactions",
    "retro_backend_options", "use_fast_filter", "filter_threshold", "retro_rerank_backend",
    "atom_map_backend", "cluster_precursors", "cluster_setting", "extract_template",
    "return_reacting_atoms", "selectivity_check",
  ]);
  // `return_reacting_atoms` is read and not obeyed. Upstream's planners send
  // `false` to `expand_one` whatever a search was asked (`api/expand_one_api.py`:
  // "Tree search always disables atom mapping"), and its frontend asks for
  // `true` by default.
  const expandOptions = expansionOptions(
    { ...expand, return_reacting_atoms: false }, models, "expand_one_options", expand.filter_threshold
  );

  // -- the tree -----------------------------------------------------------------
  const tree = body.build_tree_options ?? {};
  const logics = ["max_ppg_logic", "max_scscore_logic", "chemical_property_logic", "chemical_popularity_logic"];
  only("build_tree_options", tree, [
    "expansion_time", "max_iterations", "max_chemicals", "max_reactions", "max_templates",
    "max_branching", "max_depth", "exploration_weight", "return_first", "max_trees",
    "buyable_logic", ...logics, "max_ppg", "max_scscore", "max_chemprop_c", "max_chemprop_n",
    "max_chemprop_o", "max_chemprop_h", "min_chempop_reactants", "min_chempop_products",
    "buyables_source", "custom_buyables", "complexity_distance_guidance", "use_value_network",
  ]);
  for (const logic of logics) {
    if (!absent(tree[logic]) && tree[logic] !== "none") refuse(`build_tree_options.${logic}`);
  }
  if (tree.complexity_distance_guidance) refuse("build_tree_options.complexity_distance_guidance");
  if (tree.use_value_network) refuse("build_tree_options.use_value_network");
  // The gateway's default for Retro* is the value network on, so a request
  // that does not say has asked for it.
  if (planner === "retro_star" && absent(tree.use_value_network)) {
    refuse("build_tree_options.use_value_network left to upstream's default, which is on; say false");
  }
  if (!absent(tree.buyables_source) && tree.buyables_source.length > 0) refuse("build_tree_options.buyables_source");
  // Upstream's two bounds are `max_iterations` and `expansion_time`, a wall
  // clock. With a count given, the clock is read and not obeyed: the search
  // is then the same on every machine. With none, the clock bounds it, as it
  // bounds a guest's at MIT, and the search is kept as the count it reached
  // (`search.mjs`). Upstream's default for the clock is 30.
  let seconds = null;
  if (absent(tree.max_iterations)) {
    seconds = absent(tree.expansion_time) ? 30 : tree.expansion_time;
    if (typeof seconds !== "number" || !(seconds > 0)) refuse("build_tree_options.expansion_time that is not a positive number");
  }
  const buyable = tree.buyable_logic ?? "and";
  const termination = buyable === "and" ? { and: ["buyable"] } : buyable === "or" ? { or: ["buyable"] } : {};

  const paths = body.enumerate_paths_options ?? {};
  only("enumerate_paths_options", paths, [
    "path_format", "json_format", "sorting_metric", "validate_paths", "score_trees", "cluster_trees",
    "cluster_method", "min_samples", "min_cluster_size", "paths_only", "max_paths",
  ]);
  if (!absent(paths.path_format) && paths.path_format !== "json") refuse("enumerate_paths_options.path_format but json");
  if (!absent(paths.json_format) && paths.json_format !== "nodelink") refuse("enumerate_paths_options.json_format but nodelink");
  if (paths.paths_only) refuse("enumerate_paths_options.paths_only");

  const options = seconds === null
    ? { max_iterations: tree.max_iterations, termination_logic: termination }
    : { termination_logic: termination };
  const carry = (from, names) => {
    for (const name of names) if (!absent(from[name])) options[name] = from[name];
  };
  carry(tree, ["max_chemicals", "max_reactions", "max_templates", "max_branching", "max_depth", "return_first",
    "max_trees", "custom_buyables"]);
  if (planner === "mcts") carry(tree, ["exploration_weight"]);
  // The planner refuses `score_trees` and `cluster_trees` itself.
  carry(paths, ["sorting_metric", "validate_paths", "score_trees", "cluster_trees", "max_paths"]);

  return { target: body.smiles, options, expandOptions, seconds };
}

// The planner's `Answer` as upstream's `MCTSResponse`.
export function responseOf(answer) {
  if (answer.outcome !== "searched") {
    return { status_code: 422, message: `${answer.outcome}: ${answer.why ?? ""}`.trim(), result: null };
  }
  return {
    status_code: 200,
    message: "",
    result: { stats: answer.payload.stats, uds: answer.payload.uds, version: 2, result_id: "" },
  };
}

const MESSAGES = {
  [SUCCESS]: "Task complete!",
  [FAILURE]: "Task failed!",
  [PENDING]: "Task pending.",
  [STARTED]: "Task started.",
};

// `V1CeleryTaskAdapter`, field for field.
export function taskView(id, job) {
  // Celery assumes any id exists and calls it pending.
  const state = (job?.state ?? PENDING).toUpperCase();
  const seen = {
    task_id: id,
    state,
    complete: state === "SUCCESS",
    failed: state === "FAILURE",
    percent: state === "SUCCESS" ? 1 : 0,
    message: MESSAGES[job?.state ?? PENDING],
  };
  if (job?.state === SUCCESS) {
    seen.output = job.value.response;
    if (seen.output.status_code !== 200) {
      Object.assign(seen, { state: "FAILURE", failed: true, message: MESSAGES[FAILURE] });
    }
    return { status: 200, body: seen };
  }
  if (job?.state === FAILURE) {
    seen.output = `${job.error.name}: ${job.error.message}`;
    return { status: 500, body: seen };
  }
  return { status: 200, body: seen };
}

export const answerHash = (text) => contentHash(JSON.parse(text));

//
// `withheld(name)` says why a template set this build holds may not be asked
// yet, or null: a set that costs gigabytes of memory waits for the user to
// allow it (`web/runtime/tab.mjs`). It guards what would load the set, so a
// search already in the store still replays.
//
// `conditions` is the condition recommender's routes' other half
// (`context.mjs`'s `makeConditions`), where a runtime has that module; with
// none, its paths are the dispatcher's 501 like any other not here.
//
// `forward` is the forward predictor's (`forward.mjs`'s `makeForward`),
// likewise, and `mapper` the atom mapper's (`mapper.mjs`'s `makeMapper`),
// which a one-step expansion asks for its reacting atoms. `here` names the
// modules with data of their own that this build has, for the status route
// to list.
export function makeGateway({ runtime, store, jobs, models = ["bkms_metabolic"], withheld = () => null, conditions = null, forward = null, mapper = null, here = [] }) {
  const gate = (expandOptions) => {
    for (const backend of expandOptions.backends) {
      const why = withheld(backend.retro_model_name);
      if (why) throw new Refused(422, why);
    }
    return expandOptions;
  };
  const asked = async (planner, body) => {
    const { target, options, expandOptions, seconds } = translate(planner, body, models);
    // A search by the clock is kept under what was asked, the clock, and
    // holds the count it reached: asked again, it is that search again.
    const key = await contentHash(
      seconds === null ? { planner, target, options, expandOptions } : { planner, target, options, expandOptions, seconds }
    );
    const held = store.get("searches", key);
    if (!held) gate(expandOptions);
    return { target, options, expandOptions, seconds, key, held };
  };

  // One search: from the store if it is there, live if it is not.
  async function search(planner, body) {
    const { target, options, expandOptions, seconds, key, held } = await asked(planner, body);
    if (held) {
      const text = await runtime.replay(planner, JSON.stringify(held.request));
      return { key, live: false, response: responseOf(JSON.parse(text)) };
    }
    const started = Date.now();
    const searched = await runtime.search(planner, target, options, expandOptions, seconds);
    const answer = JSON.parse(searched.text);
    // A refusal has no recording worth keeping, and is cheap to refuse again.
    if (answer.outcome === "searched") {
      // Which row holds each expansion this search was told about.
      const expansions = {};
      for (const [smiles, request] of Object.entries(searched.expansions)) {
        expansions[smiles] = await contentHash({ smiles, options: request.options });
        store.upsert("expansions", expansions[smiles], {
          request,
          answer_sha256: await answerHash(searched.expansionTexts[smiles]),
        });
      }
      store.upsert("searches", key, {
        planner,
        request: searched.request,
        expansions,
        answer_sha256: await answerHash(searched.text),
        rounds: searched.rounds,
        replay_ms: Math.round(searched.replayMs),
        ms: Date.now() - started,
        ...(searched.clock ? { clock: searched.clock } : {}),
      });
    }
    return { key, live: true, response: responseOf(answer) };
  }

  const routes = [];
  for (const [segment, planner] of Object.entries(PLANNERS)) {
    routes.push({
      method: "POST",
      path: `/api/tree-search/${segment}/call-async`,
      // FastAPI answers a `str` as a JSON string.
      handle: async ({ body }) => {
        // Translated here as well as in the job, so that a request this build
        // cannot run is refused at the door and not from inside a task.
        await asked(planner, body);
        return jobs.submit(`tree-search/${segment}`, () => search(planner, body));
      },
    });
    routes.push({
      method: "POST",
      path: `/api/tree-search/${segment}/call-sync`,
      handle: async ({ body }) => (await search(planner, body)).response,
    });
  }
  routes.push({
    method: "GET",
    path: "/api/legacy/celery/task/:id",
    handle: ({ params }) => taskView(params.id, jobs.get(params.id)),
  });

  if (runtime.chemistry) {
    routes.push(...frontendRoutes({
      runtime, store, jobs, models, search, here, mapper,
      translate: (planner, body) => {
        const translated = translate(planner, body, models);
        gate(translated.expandOptions);
        return translated;
      },
      expansionOptions: (expand, group, threshold) => gate(expansionOptions(expand, models, group, threshold)),
      only, answerHash,
    }));
  }

  if (conditions) routes.push(...conditionRoutes({ conditions, jobs }));
  if (forward) routes.push(...forwardRoutes({ forward, jobs }));
  if (mapper) routes.push(...mapperRoutes({ mapper, jobs }));
  if (runtime.plausibility) routes.push(...filterRoutes({ plausibility: runtime.plausibility, jobs }));

  const missing = [];
  const dispatcher = makeDispatcher(routes, { missing: (call) => missing.push(call) });
  return { ...dispatcher, missing, search, models };
}

// One line a row, in order, and the hash of the lot: what a state file's
// answers are, as one name.
export async function digestOf(rows) {
  const lines = rows.map((row) => `${row.table} ${row.key} ${row.answer_sha256}`).sort();
  return sha256(lines.join("\n") + "\n");
}

export const rowsOf = (store) =>
  ["expansions", "searches"].flatMap((table) =>
    store.keys(table).map((key) => ({ table, key, answer_sha256: store.get(table, key).answer_sha256 }))
  );

// Replay every row of a state file through the ported crates and nothing
// else, and say what each replays to.
//
// `planners` and `expandOne` are the wasm-bindgen modules alone. No model, no
// catalogue and no chemistry is needed, which is the claim: what is saved is
// a complete answer.
export async function replayStore(store, { planners, expandOne }) {
  const rows = [];
  const problems = [];
  for (const key of store.keys("expansions")) {
    const held = store.get("expansions", key);
    const text = expandOne.expandRecorded(JSON.stringify(held.request));
    if (JSON.parse(text).outcome === "incomplete") problems.push(`expansions ${key}: the recording is short`);
    rows.push({ table: "expansions", key, answer_sha256: await answerHash(text) });
  }
  for (const key of store.keys("searches")) {
    const held = store.get("searches", key);
    const text = planners[held.planner].replay(JSON.stringify(held.request));
    const answer = JSON.parse(text);
    if (answer.outcome === "incomplete") problems.push(`searches ${key}: the recording is short`);
    rows.push({ table: "searches", key, answer_sha256: await answerHash(text) });
    // The search was told what each expansion answered; the expansion's own
    // recording has to replay to exactly that.
    for (const [smiles, told] of Object.entries(held.request.recording.expansions)) {
      const expansion = store.get("expansions", held.expansions?.[smiles] ?? "");
      if (!expansion) {
        problems.push(`searches ${key}: no recording for the expansion of ${smiles}`);
        continue;
      }
      const again = JSON.parse(expandOne.expandRecorded(JSON.stringify(expansion.request)));
      const results = upstreamResults({ answer: again, request: expansion.request }) ?? [];
      if (canonical(results) !== canonical(told)) {
        problems.push(`searches ${key}: the expansion of ${smiles} replays to something the search was not told`);
      }
    }
  }
  for (const row of rows) {
    const held = store.get(row.table, row.key);
    if (held.answer_sha256 !== row.answer_sha256) {
      problems.push(`${row.table} ${row.key}: saved as ${held.answer_sha256}, replays to ${row.answer_sha256}`);
    }
  }
  return { rows, digest: await digestOf(rows), problems };
}
