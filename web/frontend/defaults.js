// The settings upstream's frontend starts from, for a build that holds one
// template set and bounds a search by iterations.
//
// The frontend keeps its settings in `localStorage` and, with none saved,
// uses defaults compiled into it: the `reaxys` template set, and a search
// bounded by thirty seconds of wall clock. This build has neither. It would
// refuse both by name (`web/runtime/gateway.mjs`), which is right and is also
// a first search that fails for every visitor.
//
// So a visitor with no saved settings is given saved settings: upstream's
// defaults, with the template set this build holds, an iteration bound, and
// reacting atoms asked for only where the atom mapper was chosen: asked of a
// page without it, one step is refused by name.
// Settings a visitor has saved are never touched, and nothing is patched in
// the frontend; this writes what its own settings panel would write.
//
// A classic script and not a module: the frontend reads its settings as it
// starts, so they have to be there before its module runs.
//
// A search starts bounded by upstream's clock, thirty seconds, unless a count
// of iterations is chosen. `ITERATIONS` is what this project offers as that
// count; it is not upstream's, and no number of iterations is thirty seconds.
(() => {
  const ITERATIONS = 30;

  // `src/store/init/settings.js`, at the flake's pin.
  const pathPlanner = (model, atoms = false) => ({
    retro_backend_options: [
      {
        retro_backend: "template_relevance",
        retro_model_name: model,
        max_num_templates: 1000,
        max_cum_prob: 0.999,
        attribute_filter: [],
        threshold: 0.3,
      },
    ],
    banned_chemicals: [],
    banned_reactions: [],
    use_fast_filter: true,
    fast_filter_threshold: 0.001,
    retro_rerank_backend: "relevance_heuristic",
    atom_map_backend: "rxnmapper",
    cluster_precursors: false,
    cluster_setting: {
      feature: "original",
      cluster_method: "hdbscan",
      fp_type: "morgan",
      fp_length: 512,
      fp_radius: 1,
      classification_threshold: 0.2,
    },
    extract_template: false,
    // Upstream's default is `true`: one step then maps every precursor's
    // atoms, with a module a visitor chooses (`atom_map_rxnmapper`). A
    // search never obeys it either way.
    return_reacting_atoms: atoms,
    selectivity_check: false,
  });

  const treeBuilder = (model, atoms = false) => ({
    backend: "mcts",
    expand_one_options: { template_max_count: 1000, template_max_cum_prob: 0.999, ...pathPlanner(model, atoms) },
    build_tree_options: {
      buyable_logic: "and",
      buyables_source: null,
      expansion_time: 30,
      max_branching: 25,
      max_depth: 5,
      exploration_weight: 1,
      return_first: false,
      max_trees: 500,
      max_chemicals: null,
      max_reactions: null,
      max_templates: null,
      max_iterations: null,
      max_ppg_logic: "none",
      max_ppg: null,
      max_scscore_logic: "none",
      max_scscore: null,
      chemical_property_logic: "none",
      max_chemprop_c: null,
      max_chemprop_n: null,
      max_chemprop_o: null,
      max_chemprop_h: null,
      chemical_popularity_logic: "none",
      min_chempop_reactants: 5,
      min_chempop_products: 5,
    },
    enumerate_paths_options: {
      path_format: "json",
      json_format: "nodelink",
      sorting_metric: "plausibility",
      validate_paths: true,
      score_trees: false,
      cluster_trees: false,
      cluster_method: "hdbscan",
      min_samples: 5,
      min_cluster_size: 5,
      paths_only: false,
      max_paths: 200,
    },
    run_async: false,
  });

  // The frontend's own encoding: `encodeURIComponent(JSON.stringify(...))`.
  function seedSettings(storage, model) {
    const seeded = [];
    for (const [key, value] of [
      ["interactive_path_planner_settings", pathPlanner(model)],
      ["tree_builder_settings", treeBuilder(model)],
    ]) {
      if (storage.getItem(key) === null) {
        storage.setItem(key, encodeURIComponent(JSON.stringify(value)));
        seeded.push(key);
      }
    }
    return seeded;
  }

  const decoded = (storage, key) => {
    try {
      return JSON.parse(decodeURIComponent(storage.getItem(key)));
    } catch {
      return null;
    }
  };

  // What a search would start from, as saved: the template set and the
  // iteration bound, or null for either that the saved settings do not say.
  function starting(storage) {
    const tree = decoded(storage, "tree_builder_settings");
    return {
      model: tree?.expand_one_options?.retro_backend_options?.[0]?.retro_model_name ?? null,
      iterations: tree?.build_tree_options?.max_iterations ?? null,
      atoms: decoded(storage, "interactive_path_planner_settings")?.return_reacting_atoms ?? null,
    };
  }

  // Replace the saved settings with this build's defaults for a template set
  // and an iteration bound. Whatever else the visitor had changed in the
  // frontend's own settings panel goes: this is the way back to settings a
  // search is known to run with.
  // `iterations` null is the clock. `atoms` is whether one step asks for
  // its reacting atoms, which is upstream's default and needs the mapper.
  function start(storage, { model, iterations = null, atoms = false }) {
    const tree = treeBuilder(model, atoms);
    tree.build_tree_options.max_iterations = iterations;
    storage.setItem("interactive_path_planner_settings", encodeURIComponent(JSON.stringify(pathPlanner(model, atoms))));
    storage.setItem("tree_builder_settings", encodeURIComponent(JSON.stringify(tree)));
  }

  globalThis.amnesicDefaults = { ITERATIONS, seedSettings, starting, start };
})();
