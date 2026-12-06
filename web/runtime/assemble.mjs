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

export async function assemble(io, { model = "bkms_metabolic" } = {}) {
  const timings = {};
  const timed = async (name, body) => {
    const started = now();
    const value = await body();
    timings[name] = Math.round(now() - started);
    return value;
  };

  const chem = await timed("chem", async () => (await io.module("chem", "chem.mjs")).default());
  // Upstream's planners are on a newer RDKit than its models, and it reads
  // and spells molecules differently; a search asks this one.
  const plannerChem = await timed("planner chem", async () =>
    (await io.module("plannerChem", "chem.mjs")).default());

  // What upstream's gateway does with RDKit in its own process, between
  // searches: see `nix/chem/gateway.cpp`. No search asks it anything.
  const gatewayChem = await timed("gateway chem", async () =>
    (await io.module("gatewayChem", "chem.mjs")).default());

  const modules = await timed("modules", () => assembleModules(io));
  const planners = plannersOf(modules);

  // -- the template model -----------------------------------------------------
  const ort = await io.module("ort", "ort.wasm.min.mjs");
  ort.env.wasm.numThreads = 1; // no SharedArrayBuffer, so no isolation headers needed
  ort.env.wasm.wasmPaths = io.ortWasmPaths;
  ort.env.logLevel = "warning";
  const metaText = await io.text("model", "meta.json");
  const meta = JSON.parse(metaText);
  const graph = await timed("model bytes", () => io.bytes("model", "model.onnx"));
  const modelSha = await sha256(graph);
  // Every execution provider is named: ONNX Runtime Web falls back silently
  // when the list is left to chance.
  const session = await timed("onnx session", () =>
    ort.InferenceSession.create(graph, { executionProviders: ["wasm"], graphOptimizationLevel: "all" }));
  const templatesText = await io.text("model", "templates.jsonl");
  const set = await timed("template set", async () => new modules.template_relevance.TemplateSet(templatesText));
  const logitsFor = async (bits) => {
    const input = new Float32Array(meta.fp_size);
    for (const bit of bits) input[bit] = 1;
    const { logits } = await session.run({
      fingerprint: new ort.Tensor("float32", input, [1, meta.fp_size]),
    });
    return logits.data;
  };

  // -- the filter and the scorer ----------------------------------------------
  const filterMetaText = await io.text("filter", "meta.json");
  const filter = new modules.fast_filter.Filter(filterMetaText, await io.bytes("filter", "weights.bin"));
  const scorerMetaText = await io.text("scorer", "meta.json");
  const scorer = new modules.scscore.Scorer(scorerMetaText, await io.bytes("scorer", "weights.bin"));

  // -- the catalogue ----------------------------------------------------------
  const { CATALOGUE, casesFor, openParquet } = await io.module("pricer", "catalogue.mjs");
  const catalogue = await timed("duckdb", () => io.openCatalogue({ CATALOGUE, openParquet }));
  // Every source: `expand_one` prices a fragment with no source filter.
  const prices = async (molecules) => {
    const cases = await casesFor(catalogue.query, molecules, null);
    return JSON.parse(modules.pricer.priced(JSON.stringify({ cases }))).answers;
  };

  const services = makeServices({
    chem,
    plannerChem,
    templateSets: { [model]: { set, meta, logitsFor } },
    filter,
    filterMeta: JSON.parse(filterMetaText),
    scorer,
    scorerMeta: JSON.parse(scorerMetaText),
    prices,
  });

  return {
    services,
    expand: (smiles, options) => expandLive(modules.expand_one, services, smiles, options),
    search: (planner, target, options, expandOptions) => {
      if (!planners[planner]) throw new Error(`no planner called ${planner}`);
      return searchLive(
        { planner: planners[planner], expandOne: modules.expand_one, services },
        target,
        options,
        expandOptions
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
      // The scorer, as upstream's batch route asks it: one score a SMILES,
      // the highest of its molecules'.
      scscores: (list) => list.map((smiles) => services.scscore(smiles)),
      // The lowest price of each molecule over every source, null for one
      // the catalogue does not hold.
      async priced(list) {
        const answers = await prices(list);
        return answers.map((one) => (one.ppg ? { ppg: one.ppg, source: one.source ?? "" } : null));
      },
      // `Pricer.list_sources`: every source named, and "none" if a row has none.
      async sources() {
        const rows = await catalogue.query(
          `SELECT DISTINCT '' AS smiles, 0 AS ppg, source FROM read_parquet('${CATALOGUE}')`
        );
        const named = rows.map((row) => row.source).filter((source) => source).sort();
        return rows.some((row) => !row.source) ? [...named, "none"] : named;
      },
    },
    versions: {
      rdkit: chem.rdkitVersion(),
      planner_rdkit: plannerChem.rdkitVersion(),
      gateway_rdkit: gatewayChem.rdkitVersion(),
      ort: ort.env.versions.common,
    },
    // What a saved session says it was made against. A hash of the bytes this
    // runtime actually holds, so it is about what answered and not about what
    // a build meant to ship.
    datasets: {
      buyables: { sha256: await sha256(catalogue.bytes), schema: 1 },
      [model]: { sha256: await sha256(`${modelSha}\n${await sha256(templatesText)}\n${await sha256(metaText)}`), schema: 1 },
    },
    close() {
      catalogue.close();
    },
  };
}
