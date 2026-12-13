// What upstream's frontend asks its gateway for around a search.
//
// `gateway.mjs` answers the tree search itself. A person using the Tree
// Builder never calls that route: the frontend posts to the *controller*,
// which files a saved result, runs the search and marks the result complete,
// and the page that shows routes reads the result back by id. Before any of
// that it asks who is logged in, which template sets and buyables sources
// exist, whether the target is a molecule, and it loads every structure as an
// image by URL. Those are the routes here.
//
// Each says which of upstream's functions it stands in for. Where one answers
// less than upstream does, it says that too.
//
//   runtime   as in `gateway.mjs`, plus
//               chemistry(op, ...args)   `nix/chem/gateway.cpp`
//               sources()                the catalogue's source names
//               scscores(list)           the scorer, one score a SMILES
//               priced(list)             the catalogue's lowest price of each
//               expand(smiles, options)  one live expansion
//               replayExpansion(text)    one expansion from its recording
//   search    `gateway.mjs`'s own `search(planner, body)`
//   translate `gateway.mjs`'s, bound to this build's models
//
// # What a saved result is
//
// A row in `results`, keyed by result id, holding upstream's
// `TreeSearchSavedResults` fields except the result. The result is not saved:
// the row names the row in `searches` whose recording replays to it, and
// reading a result is that replay. So a state file holds one copy of a
// search, and what the results page shows is what the recording says.
import { Refused } from "../../amnesic/dispatch.mjs";
import { contentHash } from "../../amnesic/digest.mjs";
import { upstreamResults } from "./expand.mjs";
import { DESCRIPTION as FORWARD_DESCRIPTION, MODELS as FORWARD_MODELS, NAME as FORWARD } from "./forward.mjs";
import { DESCRIPTION as MAPPER_DESCRIPTION, NAME as MAPPER } from "./mapper.mjs";
import { tooltipRoutes } from "./tooltips.mjs";

// Upstream's guest. Nobody logs in to a page that has no server; every route
// that asks who is asking gets this.
export const GUEST = { username: "guest", email: null, full_name: null, disabled: false, is_superuser: false, last_login: null };

const BACKENDS = { mcts: "mcts", retro_star: "retro_star" };

// The modules this build answers for, as `get-backend-status` lists them. The
// frontend reads `retro_*` entries to decide which strategies to offer.
const modulesOf = (models, here = []) => [
  // The descriptions are upstream's own, as its status route gives them.
  { name: "retro_template_relevance", description: "One-step retrosynthesis model with an FFN-based template classifier", models },
  { name: "fast_filter", description: "Fast binary classification model for filtering out unlikely reaction", models: [] },
  { name: "scscore", description: "SCScorer for calculating synthetic complexity", models: [] },
  { name: "tree_search_expand_one", description: "The controller for one-step expansion in IPP and tree builder", models: [] },
  { name: "tree_search_mcts", description: "The controller for Monte Carlo Tree Search (i.e., the Tree Builder)", models: [] },
  { name: "tree_search_retro_star", description: "The controller for the Retro* planner", models: [] },
  // Listed where the build's data has it, chosen or not: the frontend
  // offers a forward model and its training sets from this.
  ...(here.includes(FORWARD) ? [{ name: FORWARD, description: FORWARD_DESCRIPTION, models: FORWARD_MODELS }] : []),
  ...(here.includes(MAPPER) ? [{ name: MAPPER, description: MAPPER_DESCRIPTION, models: [] }] : []),
];

// -- `standardize_result_tb` ---------------------------------------------------------
//
// `utils/tree_search_results_util.py`. Upstream rebuilds each route as a
// networkx graph and computes, per route, what its results page sorts by. A
// freshly made result is already in the new format, so the old-format
// conversion is not here.
//
// The sums run in networkx's node order, which is the order nodes first
// appear in the route's edges, source before target: a float sum taken in
// another order need not be the same float.
export function standardize(result, molwt) {
  const uds = result.uds;
  const nodes = uds.node_dict;
  for (const [smiles, node] of Object.entries(nodes)) {
    if (node.type === "chemical") node.molwt = molwt(smiles);
  }
  uds.pathways.forEach((edges, index) => {
    const order = [];
    const seen = new Set();
    const children = new Map();
    const hasParent = new Set();
    const meet = (id) => {
      if (!seen.has(id)) {
        seen.add(id);
        order.push(id);
      }
    };
    for (const edge of edges) {
      meet(edge.source);
      meet(edge.target);
      if (!children.has(edge.source)) children.set(edge.source, []);
      children.get(edge.source).push(edge.target);
      hasParent.add(edge.target);
    }
    const data = (id) => nodes[uds.uuid2smiles[id]];
    const root = order.find((id) => !hasParent.has(id));
    const properties = uds.pathways_properties[index];
    // A route with no edge is the target alone; upstream's `next()` on its
    // successors raises there, and the result cannot be read at all.
    if (root === undefined || !children.get(root)?.length) {
      throw new Error("a route with no reaction cannot be standardised");
    }
    const score = (reaction) => reaction.rxn_score_from_model ?? reaction.template_score;
    const first = data(children.get(root)[0]);
    const reactions = order.filter((id) => data(id).type === "reaction").map(data);
    const sum = (values) => values.reduce((total, value) => total + value, 0);
    const depthOf = (id) => {
      const below = (children.get(id) ?? []).map(depthOf);
      return (data(id).type === "reaction" ? 1 : 0) + (below.length ? Math.max(...below) : 0);
    };
    const leaves = order.filter((id) => !children.get(id)?.length).map(data);
    const prices = leaves.map((leaf) => leaf.purchase_price);
    Object.assign(properties, {
      first_step_score: score(first),
      first_step_plausibility: first.plausibility ?? 0.0,
      num_reactions: reactions.length,
      avg_score: sum(reactions.map(score)) / reactions.length,
      avg_plausibility: sum(reactions.map((r) => r.plausibility)) / reactions.length,
      min_score: Math.min(...reactions.map(score)),
      min_plausibility: Math.min(...reactions.map((r) => r.plausibility)),
      depth: depthOf(root),
      // Python's `all`: a price of zero is "no price" here, as it is upstream.
      precursor_cost: prices.every((price) => price) ? sum(prices) : null,
      atom_economy: data(root).molwt / sum(leaves.map((leaf) => leaf.molwt)),
    });
  });
  return result;
}

// -- `/api/draw` ------------------------------------------------------------------------
//
// Upstream tries, in an order that depends on `input_type` and on whether
// there is a `>` in the text, to draw a chemical, a reaction and a template,
// and answers with the first that does not raise. The order is upstream's.
// The drawings are RDKit's drawer alone; see `nix/chem/gateway.cpp`.
const truthy = (value) => value === true || value === "true" || value === "True" || value === "1";

async function draw(runtime, query) {
  const smiles = query.smiles;
  if (typeof smiles !== "string") throw new Refused(422, "smiles: field required");
  // `svg` defaults to true upstream; false asks for a PNG, which nothing here
  // can make.
  if (query.svg !== undefined && !truthy(query.svg)) throw new Refused(501, "not in this build: /api/draw as PNG");
  const transparent = truthy(query.transparent);
  const chemical = () => runtime.chemistry("drawMolecule", smiles, transparent);
  const reaction = () => runtime.chemistry("drawReaction", smiles, false, transparent);
  const template = () => runtime.chemistry("drawReaction", smiles, true, transparent);
  const type = query.input_type;
  const methods = type === "chemical" || !smiles.includes(">")
    ? [chemical, template]
    : type === "reaction"
      ? [reaction]
      : type === "template"
        ? [template]
        : [reaction, template];
  for (const method of methods) {
    const svg = await method();
    if (svg) return { status: 200, body: svg, type: "image/svg+xml" };
  }
  return { status: 400, body: { error: "Could not draw requested structure.", request: query } };
}

export function frontendRoutes({
  runtime, store, jobs, models, search, translate, expansionOptions, only, answerHash, here = [], mapper = null,
  now = () => new Date(), newId = () => crypto.randomUUID(),
}) {
  const molwts = async (result) => {
    const weights = {};
    for (const [smiles, node] of Object.entries(result.uds.node_dict)) {
      if (node.type === "chemical") weights[smiles] = await runtime.chemistry("exactMolWt", smiles);
    }
    return (smiles) => weights[smiles];
  };

  // The saved result as `list` gives it: upstream unsets the result and the
  // settings in its query, and its model then writes both as null.
  const listed = ({ search: _search, planner: _planner, settings: _settings, ...row }) => ({ ...row, result: null, settings: null });

  // -- the controller ---------------------------------------------------------------
  // `TreeSearchController.call_async`, then `tree_search_task`, then the
  // backend wrapper's `call_sync` with `run_async` set.
  function controller({ body }) {
    if (!body || typeof body !== "object") throw new Refused(422, "a search needs a JSON body");
    const { backend = "mcts", ...rest } = body;
    const planner = BACKENDS[backend];
    if (!planner) throw new Refused(422, `backend: ${JSON.stringify(backend)} is not mcts or retro_star`);
    // Upstream's controller deletes this for MCTS, whose input does not have it.
    if (planner === "mcts" && rest.build_tree_options) delete rest.build_tree_options.use_value_network;
    // Refused at the door, before a result is filed.
    translate(planner, rest);

    const id = newId();
    // Pydantic writes a `datetime` with no zone, and the frontend reads it
    // by appending a "Z". So: UTC, and no "Z".
    const stamp = now().toISOString().replace(/Z$/, "");
    const settings = Object.fromEntries(Object.entries(rest).filter(([key]) => key.includes("option")));
    const row = {
      user: GUEST.username,
      description: rest.description ?? "",
      created: stamp,
      modified: stamp,
      dt: null,
      result_id: id,
      settings,
      tags: (rest.tags ?? "").split(/[,;]/).map((tag) => tag.trim()),
      check_date: null,
      result_state: "pending",
      result_type: "tree_builder",
      revision: 0,
      target_smiles: rest.smiles,
      num_trees: 0,
      public: false,
      shared_with: [GUEST.username],
      planner,
      search: null,
    };
    store.upsert("results", id, row);
    const update = (changes) => store.upsert("results", id, { ...store.get("results", id), ...changes });

    return jobs.submit("tree-search/controller", async () => {
      update({ result_state: "started" });
      let found;
      try {
        found = await search(planner, rest);
      } catch (error) {
        update({ result_state: "failed" });
        throw error;
      }
      if (found.response.status_code !== 200) {
        update({ result_state: "failed" });
        return found;
      }
      found.response.result.result_id = id;
      update({
        result_state: "completed",
        search: found.key,
        num_trees: found.response.result.stats.total_paths,
      });
      return found;
    });
  }

  // -- one step --------------------------------------------------------------------
  // `ExpandOneWrapper`: the Interactive Path Planner's "One Step". The same
  // expansion a search asks for, kept in the same table, so one a search has
  // already made is answered from its recording and one made here is there
  // for a search.
  //
  // On this path upstream does obey `return_reacting_atoms`: every precursor
  // is atom-mapped against the target, and the target's atoms that change
  // are said beside it. That is the atom mapper's (`mapper.mjs`), where the
  // build's data has it and a visitor chose it; `atoms` says whether this
  // request asks for it. It is not part of what an expansion is kept as:
  // the recording is the search's, which never asks, and the mapping is
  // made again for a result that is shown again.
  function expansionOf(body) {
    if (!body || typeof body !== "object") throw new Refused(422, "an expansion needs a JSON body");
    only("the request", body, [
      "smiles", "retro_backend_options", "banned_chemicals", "banned_reactions", "use_fast_filter",
      "fast_filter_threshold", "retro_rerank_backend", "atom_map_backend", "cluster_precursors", "cluster_setting",
      "extract_template", "return_reacting_atoms", "selectivity_check",
    ]);
    if (typeof body.smiles !== "string" || body.smiles === "") throw new Refused(422, "smiles: field required");
    // Upstream's default is on, so a request that does not say has asked.
    const atoms = Boolean(body.return_reacting_atoms ?? true);
    if (atoms) {
      if (!mapper) throw new Refused(422, `not in this build: the request.return_reacting_atoms, which needs ${MAPPER}`);
      const backend = body.atom_map_backend ?? "rxnmapper";
      if (backend !== "rxnmapper") {
        throw new Refused(501, `not in this build: the atom mapping backend ${backend}; rxnmapper is`);
      }
    }
    const options = expansionOptions({ ...body, return_reacting_atoms: false }, "the request", body.fast_filter_threshold);
    return { smiles: body.smiles, options, atoms };
  }

  // What the route's answer has that a search's recording of the same
  // expansion does not carry: each contributor's backend options said back
  // as its `attributes`, and five keys upstream writes as null when nothing
  // filled them. Added here and not in `upstreamResults`, whose shape is
  // what every saved recording holds.
  const asTheRouteGivesIt = (results, backends) =>
    results?.map((one) => ({
      ...one,
      model_metadata: one.model_metadata.map((made) => {
        const asked = backends.find(
          (backend) => (backend.retro_backend ?? "template_relevance") === made.backend && backend.retro_model_name === made.model_name
        ) ?? {};
        return {
          ...made,
          attributes: {
            max_num_templates: asked.max_num_templates ?? 1000,
            max_cum_prob: asked.max_cum_prob ?? 0.999,
            attribute_filter: asked.attribute_filter ?? [],
          },
          reaction_id: null,
          reaction_set: null,
        };
      }),
      reaction_properties: { ...one.reaction_properties, selec_error: null, cluster_id: null, cluster_name: null },
    })) ?? null;

  async function expandOne(body) {
    const { smiles, options, atoms } = expansionOf(body);
    const key = await contentHash({ smiles, options });
    const held = store.get("expansions", key);
    let expanded;
    if (held) {
      const text = await runtime.replayExpansion(JSON.stringify(held.request));
      expanded = { answer: JSON.parse(text), request: held.request };
    } else {
      expanded = await runtime.expand(smiles, options);
      if (expanded.answer.outcome === "expanded") {
        store.upsert("expansions", key, { request: expanded.request, answer_sha256: await answerHash(expanded.text) });
      }
    }
    const result = asTheRouteGivesIt(upstreamResults(expanded), body.retro_backend_options ?? []);
    if (atoms && result?.length) {
      // `expand_one_controller.py`: each precursor as it is answered, `>>`,
      // and the target as it was asked.
      const made = await mapper.reactingAtoms(smiles, result.map((one) => one.outcome));
      result.forEach((one, at) => {
        one.reaction_properties.mapped_smiles = made[at].mapped_smiles;
        one.reaction_properties.reacting_atoms = made[at].reacting_atoms;
      });
    }
    const response = result
      ? { status_code: 200, message: "expand_one.call_raw() successfully executed.", result }
      : { status_code: 500, message: `${expanded.answer.outcome}: ${expanded.answer.why ?? ""}`.trim(), result: null };
    return { key, live: !held, response };
  }

  // -- results ------------------------------------------------------------------------
  const results = () => store.keys("results").map((key) => store.get("results", key));

  async function retrieve({ query }) {
    const row = store.get("results", query.result_id ?? "");
    if (!row) throw new Refused(404, `Result with id ${query.result_id} not found or not viewable!`);
    if (row.result_state !== "completed") throw new Refused(409, `Job not yet complete for id: ${row.result_id}!`);
    const held = store.get("searches", row.search);
    if (!held) throw new Refused(500, `Unable to standardize tb result for id: ${row.result_id}!`);
    const answer = JSON.parse(await runtime.replay(row.planner, JSON.stringify(held.request)));
    let result = { stats: answer.payload.stats, uds: answer.payload.uds, version: 2, result_id: row.result_id };
    try {
      result = standardize(result, await molwts(result));
    } catch {
      throw new Refused(500, `Unable to standardize tb result for id: ${row.result_id}!`);
    }
    const { search: _search, planner: _planner, ...saved } = row;
    return { ...saved, result };
  }

  const smilesOf = (body) => {
    if (typeof body?.smiles !== "string") throw new Refused(422, "smiles: field required");
    return body.smiles;
  };

  return [
    { method: "POST", path: "/api/tree-search/controller/call-async", handle: controller },
    { method: "POST", path: "/api/tree-search/call-async", handle: controller },
    {
      method: "POST",
      path: "/api/tree-search/expand-one/call-async",
      // A mapper that may not be asked is refused at the door, with what
      // allowing it costs, and not after the expansion it would follow.
      handle: async ({ body }) => {
        if (expansionOf(body).atoms) await mapper.allowed();
        return jobs.submit("tree-search/expand-one", () => expandOne(body));
      },
    },
    {
      method: "POST",
      path: "/api/tree-search/expand-one/call-sync",
      handle: async ({ body }) => (await expandOne(body)).response,
    },

    // `TreeSearchResultsController`. Upstream sorts by `dt`, which nothing
    // sets; newest first is what its pages then do themselves.
    {
      method: "GET",
      path: "/api/results/list",
      handle: () => results().map(listed).sort((a, b) => (a.created < b.created ? 1 : a.created > b.created ? -1 : 0)),
    },
    { method: "GET", path: "/api/results/retrieve", handle: retrieve },
    {
      method: "DELETE",
      path: "/api/results/destroy",
      handle: ({ query }) => {
        const id = query.result_id ?? "";
        if (!store.get("results", id)) {
          return { status: 500, body: { success: false, message: `Failed to delete result ${id}!` } };
        }
        // The recording stays: another result, or the same search asked
        // again, may be answered from it.
        store.delete("results", id);
        return { success: true, message: `Successfully delete result: ${id}!` };
      },
    },

    // `utils/rdkit.py`.
    {
      method: "POST",
      path: "/api/rdkit/validate",
      handle: ({ body }) => runtime.chemistry("validate", smilesOf(body)),
    },
    {
      method: "POST",
      path: "/api/rdkit/canonicalize",
      handle: async ({ body }) => {
        const smiles = smilesOf(body);
        const isomeric = body.isomericSmiles ?? true;
        const parts = smiles.includes(">") ? smiles.split(">") : [smiles];
        const spelled = [];
        for (const part of parts) {
          const one = await runtime.chemistry("canonicalize", part, isomeric);
          if (one === null) {
            // Upstream's text goes on to its whole traceback, file paths and all.
            return {
              status: 500,
              body: {
                type: smiles.includes(">") ? "rxn" : "mol",
                error: "Unable to canonicalize using RDKit, traceback: ValueError: Cannot parse smiles with rdkit.",
              },
            };
          }
          spelled.push(one);
        }
        return { type: smiles.includes(">") ? "rxn" : "mol", smiles: spelled.join(">") };
      },
    },

    // `wrappers/scscore/batch.py`.
    {
      method: "POST",
      path: "/api/scscore/batch/call-sync",
      handle: async ({ body }) => {
        if (!Array.isArray(body?.smiles)) throw new Refused(422, "smiles: a list is required");
        const scores = await runtime.scscores(body.smiles);
        return {
          status_code: 200,
          // Upstream's batch wrapper says nothing here.
          message: "",
          result: Object.fromEntries(body.smiles.map((smiles, i) => [smiles, scores[i]])),
        };
      },
    },

    // `utils/buyables.py` `lookup`: the lowest price of each molecule, keyed
    // by its canonical SMILES; one the catalogue does not hold is left out.
    // Upstream's rows also carry `lead_time` and `properties`, which the slim
    // catalogue does not.
    {
      method: "POST",
      path: "/api/buyables/lookup",
      handle: async ({ body }) => {
        if (!Array.isArray(body?.smiles)) throw new Refused(422, "smiles: a list is required");
        const sources = body.source;
        if (sources !== undefined && sources !== null && sources.length > 0) {
          throw new Refused(422, "not in this build: a buyables lookup narrowed to a source");
        }
        const isomeric = body.isomeric_smiles ?? true;
        const names = [];
        for (const smiles of body.smiles) {
          const canonical = (body.canonicalize ?? true)
            ? await runtime.chemistry("canonicalize", smiles, isomeric)
            : null;
          names.push(canonical || smiles);
        }
        const found = await runtime.priced(names);
        const result = {};
        names.forEach((name, i) => {
          if (found[i]) result[name] = { ppg: found[i].ppg, source: found[i].source };
        });
        return {
          result,
          query: { smiles: body.smiles, source: sources ?? null, canonicalize: body.canonicalize ?? true, isomeric_smiles: isomeric },
        };
      },
    },

    // `utils/historian.py` `lookup_smiles_list`: how often a molecule appears
    // in the reactions the templates came from, in the corpora named or in
    // all. Answered from the precedent counts this runtime holds; zero for
    // every molecule where it holds none, and for a corpus it does not have.
    {
      method: "POST",
      path: "/api/historian/lookup-smiles-list",
      handle: async ({ body, query }) => {
        if (!Array.isArray(body?.smiles_list)) throw new Refused(422, "smiles_list: a list is required");
        // The method is bound to the route as it is written, so its two
        // lists are read from the body and its two booleans from the query:
        // `canonicalize` in a body is not read, by upstream or here.
        const said = (value, otherwise) =>
          value === undefined ? otherwise : !["false", "0", "off", "no", "f", "n"].includes(String(value).toLowerCase());
        const canonicalize = said(query?.canonicalize, true);
        const isomeric = said(query?.isomeric_smiles, true);
        const asked = [];
        for (const smiles of body.smiles_list) {
          // `self.canonicalize(...) or smiles`
          asked.push(canonicalize ? (await runtime.chemistry("canonicalize", smiles, isomeric)) || smiles : smiles);
        }
        const counts = runtime.precedents
          ? await runtime.precedents(asked, body.template_sets ?? null)
          : asked.map(() => ({ as_reactant: 0, as_product: 0 }));
        return Object.fromEntries(body.smiles_list.map((smiles, i) => [smiles, counts[i]]));
      },
    },

    // `utils/draw.py`. The service worker brings these here: an `<img>` is
    // loaded by the browser, and never passes the frontend's `fetch`.
    { method: "GET", path: "/api/draw", handle: ({ query }) => draw(runtime, query) },

    // `utils/template.py` `sets`. Upstream lists each set's attribute names;
    // attribute filters are not in this build, so none are offered.
    { method: "GET", path: "/api/template/sets", handle: () => ({ template_sets: models, attributes: Object.fromEntries(models.map((name) => [name, []])) }) },

    // `utils/buyables.py` `sources`.
    { method: "GET", path: "/api/buyables/sources", handle: async () => ({ sources: await runtime.sources() }) },

    // `wrappers/registry.py` `get_backend_status`.
    {
      method: "GET",
      path: "/api/admin/get-backend-status",
      handle: () => ({
        modules: modulesOf(models, here).map(({ name, description, models }) => ({
          name,
          description,
          available_model_names: models,
          to_start: true,
          ready: true,
          backend_url: "",
        })),
      }),
    },

    // `utils/frontend_config.py`: what a deployment set in its database.
    // Nothing is set, so every optional feature of the frontend is off.
    { method: "GET", path: "/api/frontend-config/get-all-config", handle: () => [] },

    // `utils/user.py`, for the one user there is.
    { method: "GET", path: "/api/user/get-current-user", handle: () => ({ ...GUEST }) },
    { method: "GET", path: "/api/user/am-i-superuser", handle: () => false },

    // `app.py`'s tooltip router: a text a path.
    ...tooltipRoutes(),

    // `utils/banned_chemicals.py`, `utils/banned_reactions.py`: the guest's
    // lists, which are empty and cannot be added to in this build.
    { method: "GET", path: "/api/banlist/chemicals/get", handle: () => [] },
    { method: "GET", path: "/api/banlist/reactions/get", handle: () => [] },
  ];
}
