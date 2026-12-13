// Load everything a live expansion needs, under node.
//
// The assembly is `web/runtime/assemble.mjs`, which the page's worker runs
// too. This file is node's `io`: bytes come off disk, modules are imported by
// path, and DuckDB is the blocking build. Nothing else differs.
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const load = (path) => import(pathToFileURL(resolve(path)).href);

// A `model` path starts with the name of a template set, as the site's
// `model/<name>/` does; here each set is a directory of its own.
export function nodeIo(dirs) {
  const { chemDir, plannerChemDir, gatewayChemDir, moduleDir, modelDirs, filterDir, scorerDir, contextDir, forwardDir, forwardChemDir, mapperDir, mapperChemDir, duckdbDir, ortDir, pricerDir,
    cataloguePath, precedents = [] } = dirs;
  const where = {
    chem: chemDir,
    plannerChem: plannerChemDir,
    gatewayChem: gatewayChemDir,
    module: moduleDir,
    filter: filterDir,
    scorer: scorerDir,
    context: contextDir,
    forward: forwardDir,
    forwardChem: forwardChemDir,
    mapper: mapperDir,
    mapperChem: mapperChemDir,
    ort: resolve(ortDir, "dist"),
    pricer: pricerDir,
  };
  const path = (kind, rel) => {
    if (kind === "model") {
      const [name, ...rest] = rel.split("/");
      if (!modelDirs[name]) {
        throw new Error(`no template set ${name}; this build has ${Object.keys(modelDirs).join(", ")}`);
      }
      return resolve(modelDirs[name], ...rest);
    }
    if (!where[kind]) throw new Error(`no directory for ${kind}`);
    return resolve(where[kind], rel);
  };
  return {
    module: (kind, rel) => load(path(kind, rel)),
    bytes: async (kind, rel) => readFileSync(path(kind, rel)),
    text: async (kind, rel) => readFileSync(path(kind, rel), "utf8"),
    ortWasmPaths: pathToFileURL(resolve(ortDir, "dist")).href + "/",
    async openCatalogue({ CATALOGUE, openParquet }) {
      const duckdbModule = await load(`${duckdbDir}/duckdb.cjs`);
      const duckdb = duckdbModule.default ?? duckdbModule;
      const db = await duckdb.createDuckDB(
        {
          mvp: { mainModule: resolve(duckdbDir, "duckdb.wasm") },
          eh: { mainModule: resolve(duckdbDir, "duckdb.wasm") },
        },
        new duckdb.ConsoleLogger(duckdb.LogLevel.WARNING),
        duckdb.NODE_RUNTIME
      );
      await db.instantiate();
      const bytes = new Uint8Array(readFileSync(resolve(cataloguePath)));
      db.registerFileBuffer(CATALOGUE, bytes);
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
      // The precedent counts this runtime was given, a file a corpus, as a
      // page registers the ones its visitor chose (`web/runtime/worker.mjs`).
      const corpora = [];
      for (const one of precedents) {
        const name = `precedents-${one.named}.parquet`;
        const held = new Uint8Array(readFileSync(resolve(one.path)));
        const sha256 = createHash("sha256").update(held).digest("hex");
        db.registerFileBuffer(name, held);
        corpora.push({ named: one.named, file: name, sha256 });
      }
      const plain = (sql) => [...conn.query(sql)].map((row) => row.toJSON());
      return {
        query,
        plain,
        precedents: corpora,
        bytes,
        close() {
          conn.close();
          db.reset?.();
        },
      };
    },
  };
}

export async function loadRuntime(dirs, { model = "bkms_metabolic" } = {}) {
  const { assemble } = await load(`${dirs.runtimeDir}/web/runtime/assemble.mjs`);
  return assemble(nodeIo(dirs), { model, models: Object.keys(dirs.modelDirs) });
}
