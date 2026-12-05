// The ported pricer, over the Parquet catalogue, through DuckDB-WASM.
//
// usage: node run.mjs <duckdb dir> <module dir> <catalogue.parquet> \
//                     <corpus.txt> <out.jsonl> [source,source,...]
//
// One molecule per line in, one JSON answer per line out, in the same order.
// The corpus is a text file because that is what the comparison's other arms
// read, and because a molecule list is the one input here that a person might
// want to write by hand.
//
// Three pieces, and the seams between them are the point:
//
//   DuckDB-WASM  the query engine, pinned in `nix/duckdb`
//   catalogue.mjs  the SQL, which does not know which API ran it
//   modules/pricer  the rules, which do not know a query engine exists
//
// Timings go to stderr. Nothing here is a performance claim -- the page has
// not been measured and PLAN.md says so -- but the numbers that would decide
// whether to drop DuckDB for the buyables are cheap to print while the engine
// is already loaded.
import { readFileSync, writeFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import { CATALOGUE, casesFor, openParquet } from "./catalogue.mjs";

const [duckdbDir, moduleDir, cataloguePath, corpusPath, outPath, sourcesArg] =
  process.argv.slice(2);
if (!duckdbDir || !moduleDir || !cataloguePath || !corpusPath || !outPath) {
  console.error(
    "usage: node run.mjs <duckdb dir> <module dir> <catalogue.parquet> " +
      "<corpus.txt> <out.jsonl> [sources]"
  );
  process.exit(2);
}

const here = dirname(fileURLToPath(import.meta.url));
const load = (path) => import(pathToFileURL(resolve(path)).href);

// `--param sources=` cannot produce an empty list on purpose, so an empty
// string here means "every source" rather than "no source". The empty list is
// a different input and a reachable one -- it short-circuits to "nothing is
// purchasable" -- and it gets its own spelling: `sources=[]`.
const sources =
  sourcesArg === undefined || sourcesArg === ""
    ? null
    : sourcesArg === "[]"
      ? []
      : sourcesArg.split(",").map((s) => s.trim()).filter((s) => s !== "");

// Blank lines and comments are skipped, which has one consequence worth
// naming: the empty molecule cannot be asked about through a line-based
// corpus, and upstream's catalogue does sell it (three rows with `smiles: ""`,
// cheapest 15). Nothing on the search path asks -- MCTS looks up what RDKit
// canonicalised -- so the gap is in the corpus format, not in the rules, and
// `modules/pricer`'s tests cover the molecule itself.
const molecules = readFileSync(resolve(corpusPath), "utf8")
  .split("\n")
  .map((line) => line.trim())
  .filter((line) => line !== "" && !line.startsWith("#"));

// -- the engine ---------------------------------------------------------------

// A CommonJS bundle, imported for its default export: see `nix/duckdb` for
// why it is not ESM.
const duckdbModule = await load(`${duckdbDir}/duckdb.cjs`);
const duckdb = duckdbModule.default ?? duckdbModule;
const started = Date.now();
const db = await duckdb.createDuckDB(
  {
    mvp: { mainModule: resolve(duckdbDir, "duckdb.wasm") },
    eh: { mainModule: resolve(duckdbDir, "duckdb.wasm") },
  },
  new duckdb.ConsoleLogger(duckdb.LogLevel.WARNING),
  duckdb.NODE_RUNTIME
);
await db.instantiate();
const loaded = Date.now() - started;

// Registered as a buffer, not as a path, because that is what the page can do:
// a static host serves the file, a fetch gives bytes, and the SQL is the same
// string in both places. 5.42 MB held in memory is what phase 3 already says
// the buyables are.
const bytes = readFileSync(resolve(cataloguePath));
db.registerFileBuffer(CATALOGUE, new Uint8Array(bytes));

const conn = db.connect();

/// Rows as plain objects. Arrow hands back struct rows whose values may be
/// dictionary-encoded -- `source` is, in the file this reads -- so every value
/// is converted here rather than left for the rules to wonder about.
///
/// Not async, though `catalogue.mjs` awaits it: this is the blocking API, and
/// an `await` on its return value costs a microtask.
const query = (sql) => {
  const table = conn.query(sql);
  const rows = [];
  for (const row of table) {
    rows.push({
      smiles: String(row.smiles),
      ppg: Number(row.ppg),
      source: row.source === null || row.source === undefined ? null : String(row.source),
    });
  }
  return rows;
};

// Under node the extension is found under HOME rather than installed from a
// repository, so there is no repository to name: see `nix/duckdb`.
await openParquet(query);

// -- the rules ----------------------------------------------------------------

const pricer = await load(`${moduleDir}/pricer/pricer.js`);
await pricer.default({
  module_or_path: readFileSync(resolve(moduleDir, "pricer/pricer_bg.wasm")),
});

const askedAt = Date.now();
const cases = await casesFor(query, molecules, sources);
const queried = Date.now() - askedAt;

const answered = JSON.parse(pricer.priced(JSON.stringify({ cases })));
const answers = answered.answers;
if (answers.length !== molecules.length) {
  // The module answers one case per case asked; a count that does not match
  // means the batch was reshaped somewhere, and writing it out would hand the
  // comparison a file whose nth line is about some other molecule.
  console.error(
    `pricer: asked about ${molecules.length} molecule(s) and got ${answers.length} answer(s)`
  );
  process.exit(1);
}

writeFileSync(
  resolve(outPath),
  answers.map((answer) => JSON.stringify(answer)).join("\n") + "\n"
);

const found = answers.filter((a) => a.buyable).length;
const rows = answers.reduce((total, a) => total + a.rows, 0);
console.error(
  `pricer: ${answers.length} molecule(s), ${found} purchasable, ${rows} row(s) matched -> ${outPath}`
);
console.error(
  `pricer: engine ${loaded} ms, ${Math.ceil(molecules.length / 1000)} query/queries ${queried} ms, ` +
    `catalogue ${(bytes.length / 1e6).toFixed(2)} MB`
);

conn.close();
// Nothing after this needs the engine, and the blocking bindings keep the
// module alive otherwise.
db.reset?.();
