// Everything a live expansion or a search needs, put together.
//
// Shared by node (`nix/live/load.mjs`) and the page's worker
// (`web/runtime/worker.mjs`), so that the two differ in where bytes come from
// and in nothing else. That difference is `io`:
//
//   io.module(kind, path)   -> Promise<an ES module>
//   io.bytes(kind, path)    -> Promise<Uint8Array>
//   io.text(kind, path)     -> Promise<string>
//   io.ortWasmPaths         where ONNX Runtime Web finds its own .wasm
//   io.openCatalogue({ CATALOGUE, openParquet })
//                           -> Promise<{ query(sql) -> rows, bytes, close() }>
//                              with the catalogue registered under CATALOGUE
//
// `kind` names a directory: chem, plannerChem, gatewayChem, module, model,
// filter, scorer, ort, pricer. Node reads them off disk; the worker fetches them from the
// host that served the page.
//
// The inference backend is ONNX Runtime Web's CPU-WASM build in both places,
// not onnxruntime-node, so the logits under node are the tab's logits.
import { reactionBits } from "./context.mjs";
import { makeServices, expandLive } from "./expand.mjs";
import { searchLive } from "./search.mjs";
import { sha256 } from "../../amnesic/digest.mjs";

export const MODULES = ["expand_one", "template_relevance", "fast_filter", "scscore", "pricer", "mcts", "retro_star"];


const GATEWAY_CHEMISTRY = ["canonicalize", "validate", "exactMolWt", "drawMolecule", "drawReaction"];

const now = () => (typeof performance === "object" ? performance.now() : Date.now());

// The wasm-bindgen modules alone: enough to replay a recording, and nothing
// that needs a model, a catalogue or the chemistry. What a saved session is
// replayed with.
export async function assembleModules(io, names = MODULES) {
  const loaded = await Promise.all(
    names.map(async (name) => {
      const module = await io.module("module", `${name}/${name}.js`);
      await module.default({ module_or_path: await io.bytes("module", `${name}/${name}_bg.wasm`) });
      return [name, module];
    })
  );
  return Object.fromEntries(loaded);
}

export const plannersOf = (modules) => ({
  mcts: { name: "mcts", replay: (request) => modules.mcts.searchRecorded(request) },
  retro_star: { name: "retro_star", replay: (request) => modules.retro_star.retroStarRecorded(request) },
});

// The runtime in parts, each loaded the first time it is asked for.
//
// A page that only shows a saved session needs the planners, to replay it,
// and the gateway's chemistry, to weigh and draw what the replay names. It
// does not need a 160 MB model, and a visitor who loads a file to look at it
// should not wait for one. So there are four tiers:
//
//   replay()      the crates and the gateway's chemistry
//   catalogue()   DuckDB over the buyables, for prices and source names
//   scoring()     the scorer and the chemistry it fingerprints with
//   live()        everything else: the planners' chemistry, the filter and
//                 ONNX Runtime, on top of the other three
//
// A template set is not a tier. A build may hold several (`models`), the
// largest of them near a gigabyte, and each is fetched when a question first
// names it: `(await live()).templateSet(name)`.
//
// Each returns a promise for its part and loads it once. `loaded()` says
// which have been asked for, and `timings` what each step took.
export function assembleLazily(io, { models = ["bkms_metabolic"] } = {}) {
  const timings = {};
  const asked = new Set();
  const timed = async (name, body) => {
    const started = now();
    const value = await body();
    timings[name] = Math.round(now() - started);
    return value;
  };
  const once = (name, body) => {
    let made;
    return () => {
      asked.add(name);
      return (made ??= body());
    };
  };

  const replay = once("replay", async () => {
    // What upstream's gateway does with RDKit in its own process, between
    // searches: see `nix/chem/gateway.cpp`. No search asks it anything.
    const gatewayChem = await timed("gateway chem", async () =>
      (await io.module("gatewayChem", "chem.mjs")).default());
    const modules = await timed("modules", () => assembleModules(io));
    return { gatewayChem, modules, planners: plannersOf(modules) };
  });

  const catalogue = once("catalogue", async () => {
    const { modules } = await replay();
    const { CATALOGUE, casesFor, countsFor, openParquet, tableOf } = await io.module("pricer", "catalogue.mjs");
    const opened = await timed("duckdb", () => io.openCatalogue({ CATALOGUE, openParquet }));
    // One file under CATALOGUE, unless the page registered a file a vendor.
    const files = opened.files ?? [CATALOGUE];
    // Every source: `expand_one` prices a fragment with no source filter.
    const prices = async (molecules) => {
      const cases = await casesFor(opened.query, molecules, null, files);
      return JSON.parse(modules.pricer.priced(JSON.stringify({ cases }))).answers;
    };
    // The precedent counts registered beside the catalogue: a page's, where
    // its visitor chose some. Nothing else registers any.
    const corpora = opened.precedents ?? [];
    return {
      prices,
      bytes: opened.bytes,
      close: () => opened.close(),
      // What the counts are of, for a session to say what it was made
      // against: the files, by the hashes they were fetched under.
      corpora: corpora.map(({ named, sha256 }) => ({ named, sha256 })),
      // `MongoHistorian.lookup_smiles` for each of `list`, as written: how
      // often it is a reactant and a product in the corpora `named`, or in
      // all that are here. Upstream names a corpus `reaxys:something` for a
      // subset of it, and reads the part before the colon.
      async counted(list, named = null) {
        const wanted = named && named.length ? new Set(named.map((one) => String(one).split(":")[0])) : null;
        const files = corpora.filter((one) => !wanted || wanted.has(one.named)).map((one) => one.file);
        return countsFor(opened.plain, list, files);
      },
      // `Pricer.list_sources`: every source named, and "none" if a row has none.
      async sources() {
        if (!files.length) return [];
        const rows = await opened.query(`SELECT DISTINCT '' AS smiles, 0 AS ppg, source FROM ${tableOf(files)}`);
        const named = rows.map((row) => row.source).filter((source) => source).sort();
        return rows.some((row) => !row.source) ? [...named, "none"] : named;
      },
      // The lowest price of each molecule over every source, null for one
      // the catalogue does not hold.
      async priced(list) {
        const answers = await prices(list);
        return answers.map((one) => (one.ppg ? { ppg: one.ppg, source: one.source ?? "" } : null));
      },
    };
  });

  // The scorer and the chemistry it fingerprints with. A page showing a
  // saved result asks for SCScores of what it draws, and that must not cost
  // the template model.
  const scoring = once("scoring", async () => {
    const { modules } = await replay();
    const chem = await timed("chem", async () => (await io.module("chem", "chem.mjs")).default());
    const scorerMetaText = await io.text("scorer", "meta.json");
    const scorer = new modules.scscore.Scorer(scorerMetaText, await io.bytes("scorer", "weights.bin"));
    const scorerMeta = JSON.parse(scorerMetaText);
    const { scscore } = makeServices({ chem, scorer, scorerMeta });
    return {
      chem,
      scorer,
      scorerMeta,
      // As upstream's batch route asks: one score a SMILES, the highest of
      // its molecules'.
      scscores: (list) => list.map((smiles) => scscore(smiles)),
    };
  });

  const live = once("live", async () => {
    const { chem, scorer, scorerMeta, scscores } = await scoring();
    // Upstream's planners are on a newer RDKit than its models, and it reads
    // and spells molecules differently; a search asks this one.
    const plannerChem = await timed("planner chem", async () =>
      (await io.module("plannerChem", "chem.mjs")).default());
    const { modules, planners, gatewayChem } = await replay();

    const held = await catalogue();
    // What a saved session says it was made against. A hash of the bytes
    // this runtime actually holds, so it is about what answered and not
    // about what a build meant to ship. A template set is added when it
    // loads, which is before it answers anything.
    const datasets = {
      buyables: { sha256: await sha256(held.bytes), schema: 1 },
      // Always said, with none as with some, so that a session made with
      // other counts is stale here and not unreadable.
      precedents: { sha256: await sha256(new TextEncoder().encode(JSON.stringify(held.corpora))), schema: 1 },
    };

    // -- the template models --------------------------------------------------
    const ort = await io.module("ort", "ort.wasm.min.mjs");
    ort.env.wasm.numThreads = 1; // no SharedArrayBuffer, so no isolation headers needed
    ort.env.wasm.wasmPaths = io.ortWasmPaths;
    ort.env.logLevel = "warning";
    const loadSet = async (name) => {
      const metaText = await io.text("model", `${name}/meta.json`);
      const meta = JSON.parse(metaText);
      const graph = await timed(`${name}: model bytes`, () => io.bytes("model", `${name}/model.onnx`));
      const modelSha = await sha256(graph);
      // Every execution provider is named: ONNX Runtime Web falls back silently
      // when the list is left to chance.
      const session = await timed(`${name}: onnx session`, () =>
        ort.InferenceSession.create(graph, { executionProviders: ["wasm"], graphOptimizationLevel: "all" }));
      const templatesText = await io.text("model", `${name}/templates.jsonl`);
      const set = await timed(`${name}: template set`, async () => new modules.template_relevance.TemplateSet(templatesText));
      const logitsFor = async (bits) => {
        const input = new Float32Array(meta.fp_size);
        for (const bit of bits) input[bit] = 1;
        const { logits } = await session.run({
          fingerprint: new ort.Tensor("float32", input, [1, meta.fp_size]),
        });
        return logits.data;
      };
      datasets[name] = {
        sha256: await sha256(`${modelSha}\n${await sha256(templatesText)}\n${await sha256(metaText)}`),
        schema: 1,
      };
      return { set, meta, logitsFor };
    };
    // Loaded once each; a load that failed is tried again when next asked.
    const templateSets = {};
    for (const name of models) {
      let made;
      templateSets[name] = () =>
        (made ??= loadSet(name).catch((error) => {
          made = undefined;
          throw error;
        }));
    }

    // -- the filter and the scorer --------------------------------------------
    const filterMetaText = await io.text("filter", "meta.json");
    const filter = new modules.fast_filter.Filter(filterMetaText, await io.bytes("filter", "weights.bin"));

    // The filter asked on its own, as upstream's `/fast_filter_evaluate`
    // asks it: the two strings as given, and the zero fingerprint for one
    // RDKit cannot read.
    const filterMeta = JSON.parse(filterMetaText);
    const filterFp = (part) => {
      const fp = new Float32Array(filterMeta.fp_len);
      for (const bit of chem.morganBits(part, filterMeta.fp_radius, filterMeta.fp_len, filterMeta.use_chirality) ?? []) fp[bit] = 1;
      return fp;
    };
    const plausibility = (reactants, product) => filter.score(filterFp(product), filterFp(reactants));

    const services = makeServices({
      chem,
      plannerChem,
      templateSets,
      filter,
      filterMeta,
      scorer,
      scorerMeta,
      prices: held.prices,
      precedents: held.counted,
    });

    return {
      services,
      plausibility,
      expand: (smiles, options) => expandLive(modules.expand_one, services, smiles, options),
      async search(planner, target, options, expandOptions, seconds = null) {
        if (!planners[planner]) throw new Error(`no planner called ${planner}`);
        // A search by the clock is not charged for loading what it asks.
        if (seconds !== null) {
          for (const backend of expandOptions.backends ?? []) await templateSets[backend.retro_model_name]?.();
        }
        return searchLive(
          { planner: planners[planner], expandOne: modules.expand_one, services },
          target,
          options,
          expandOptions,
          seconds
        );
      },
      planners,
      modules,
      timings,
      // The gateway's own answers, for `web/runtime/frontend.mjs`.
      gateway: {
        chemistry(op, ...args) {
          if (!GATEWAY_CHEMISTRY.includes(op)) throw new Error(`the gateway's chemistry has no ${op}`);
          return gatewayChem[op](...args);
        },
        scscores,
        priced: held.priced,
        sources: held.sources,
        precedents: held.counted,
        // A reaction's fingerprints as the condition recommender takes
        // them, by the models' chemistry.
        reactionBits: (smiles, params) => reactionBits(chem, params, smiles),
      },
      versions: {
        rdkit: chem.rdkitVersion(),
        planner_rdkit: plannerChem.rdkitVersion(),
        gateway_rdkit: gatewayChem.rdkitVersion(),
        ort: ort.env.versions.common,
      },
      datasets,
      models,
      // Load a template set ahead of the first question that names it.
      async templateSet(name) {
        if (!templateSets[name]) throw new Error(`no template set ${name}; this build has ${models.join(", ")}`);
        await templateSets[name]();
      },
      close() {
        held.close();
      },
    };
  });

  return {
    replay,
    catalogue,
    scoring,
    live,
    timings,
    loaded: () => [...asked].sort(),
    // The gateway's chemistry alone, which the replay tier carries.
    async chemistry(op, ...args) {
      if (!GATEWAY_CHEMISTRY.includes(op)) throw new Error(`the gateway's chemistry has no ${op}`);
      return (await replay()).gatewayChem[op](...args);
    },
  };
}

// Everything at once: what a runner under node wants, and what the lazy
// form gives when its last tier is asked for.
export async function assemble(io, { model = "bkms_metabolic", models = [model] } = {}) {
  const live = await assembleLazily(io, { models }).live();
  await live.templateSet(model);
  return live;
}
