// Load everything a live expansion needs, under node.
//
// The page will load the same things from URLs into a worker; this is the
// node arm, and it differs in where bytes come from and in nothing else. The
// inference backend is ONNX Runtime Web's CPU-WASM build in both places —
// not onnxruntime-node — so the logits are the tab's logits.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const load = (path) => import(pathToFileURL(resolve(path)).href);

export async function loadRuntime(dirs, { model = "bkms_metabolic" } = {}) {
  const { chemDir, plannerChemDir, moduleDir, modelDir, filterDir, scorerDir, duckdbDir, ortDir, runtimeDir,
    pricerDir, cataloguePath } = dirs;
  const timings = {};
  const timed = async (name, body) => {
    const started = Date.now();
    const value = await body();
    timings[name] = Date.now() - started;
    return value;
  };

  const { makeServices, expandLive } = await load(`${runtimeDir}/web/runtime/expand.mjs`);
  const { searchLive } = await load(`${runtimeDir}/web/runtime/search.mjs`);

  const chem = await timed("chem", async () =>
    (await load(`${chemDir}/chem.mjs`)).default());
  // Upstream's planners are on a newer RDKit than its models, and it reads
  // and spells molecules differently; a search asks this one.
  const plannerChem = await timed("planner chem", async () =>
    (await load(`${plannerChemDir}/chem.mjs`)).default());

  const wasm = async (name) => {
    const module = await load(`${moduleDir}/${name}/${name}.js`);
    await module.default({
      module_or_path: readFileSync(resolve(moduleDir, `${name}/${name}_bg.wasm`)),
    });
    return module;
  };
  const [expandOne, templRel, fastFilter, scscore, pricer, mcts, retroStar] = await timed(
    "modules",
    () =>
      Promise.all(
        ["expand_one", "template_relevance", "fast_filter", "scscore", "pricer", "mcts", "retro_star"]
          .map(wasm)
      )
  );
  const planners = {
    mcts: { name: "mcts", replay: (request) => mcts.searchRecorded(request) },
    retro_star: { name: "retro_star", replay: (request) => retroStar.retroStarRecorded(request) },
  };

  // -- the template model -----------------------------------------------------
  const ort = await load(`${ortDir}/dist/ort.wasm.min.mjs`);
  ort.env.wasm.numThreads = 1;
  ort.env.wasm.wasmPaths = pathToFileURL(resolve(ortDir, "dist")).href + "/";
  ort.env.logLevel = "warning";
  const meta = JSON.parse(readFileSync(`${modelDir}/meta.json`, "utf8"));
  const session = await timed("onnx session", () =>
    ort.InferenceSession.create(readFileSync(`${modelDir}/model.onnx`), {
      executionProviders: ["wasm"],
      graphOptimizationLevel: "all",
    }));
  const set = await timed("template set", async () =>
    new templRel.TemplateSet(readFileSync(`${modelDir}/templates.jsonl`, "utf8")));
  const logitsFor = async (bits) => {
    const input = new Float32Array(meta.fp_size);
    for (const bit of bits) input[bit] = 1;
    const { logits } = await session.run({
      fingerprint: new ort.Tensor("float32", input, [1, meta.fp_size]),
    });
    return logits.data;
  };

  // -- the filter and the scorer ----------------------------------------------
  const filterMetaText = readFileSync(`${filterDir}/meta.json`, "utf8");
  const filter = new fastFilter.Filter(filterMetaText, readFileSync(`${filterDir}/weights.bin`));
  const scorerMetaText = readFileSync(`${scorerDir}/meta.json`, "utf8");
  const scorer = new scscore.Scorer(scorerMetaText, readFileSync(`${scorerDir}/weights.bin`));

  // -- the catalogue ----------------------------------------------------------
  const { CATALOGUE, casesFor, openParquet } = await load(`${pricerDir}/catalogue.mjs`);
  const duckdbModule = await load(`${duckdbDir}/duckdb.cjs`);
  const duckdb = duckdbModule.default ?? duckdbModule;
  const db = await timed("duckdb", async () => {
    const made = await duckdb.createDuckDB(
      {
        mvp: { mainModule: resolve(duckdbDir, "duckdb.wasm") },
        eh: { mainModule: resolve(duckdbDir, "duckdb.wasm") },
      },
      new duckdb.ConsoleLogger(duckdb.LogLevel.WARNING),
      duckdb.NODE_RUNTIME
    );
    await made.instantiate();
    return made;
  });
  db.registerFileBuffer(CATALOGUE, new Uint8Array(readFileSync(resolve(cataloguePath))));
  const conn = db.connect();
  const query = (sql) => {
    const rows = [];
    for (const row of conn.query(sql)) {
      rows.push({
        smiles: String(row.smiles),
        ppg: Number(row.ppg),
        source: row.source === null || row.source === undefined ? null : String(row.source),
      });
    }
    return rows;
  };
  await openParquet(query);
  // Every source: `expand_one` prices a fragment with no source filter.
  const prices = async (molecules) => {
    const cases = await casesFor(query, molecules, null);
    return JSON.parse(pricer.priced(JSON.stringify({ cases }))).answers;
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
    expand: (smiles, options) => expandLive(expandOne, services, smiles, options),
    search: (planner, target, options, expandOptions) => {
      if (!planners[planner]) throw new Error(`no planner called ${planner}`);
      return searchLive(
        { planner: planners[planner], expandOne, services },
        target,
        options,
        expandOptions
      );
    },
    planners,
    timings,
    versions: { rdkit: chem.rdkitVersion(), planner_rdkit: plannerChem.rdkitVersion(), ort: ort.env.versions.common },
    close() {
      conn.close();
      db.reset?.();
    },
  };
}
