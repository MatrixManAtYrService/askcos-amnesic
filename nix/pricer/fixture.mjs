// A catalogue small enough to reason about, written by DuckDB itself.
//
// usage: node fixture.mjs <duckdb dir> <out.parquet>
//
// Six rows and five molecules, each one there to make a different answer
// happen: two vendors at different prices, one vendor only, a tie between two
// vendors at the cheapest price, and a row with no source at all -- which
// upstream's `PricerResponse` refuses, so the molecule comes back
// unpurchasable even though a price is sitting right there.
//
// It exists as a file of its own because three things want the same fixture:
// the build-time check of the node runner, the page (so the panel answers
// something before anybody has 5.42 MB of real catalogue to hand), and the
// browser arm's own smoke test. A second copy of these rows would be a second
// set of expected answers to keep in step.
//
// `COPY ... TO ... (FORMAT PARQUET)` means no committed binary and no second
// Parquet writer anywhere in the repository. It also means a fixture cannot be
// written at all unless the pinned extension was found, which is a check worth
// having for free.
import { writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

/// `[smiles, ppg, source]`, in the order they go into the file -- which is the
/// order an unsorted scan hands back, and so the order a tie is decided in.
export const ROWS = [
  ["CCO", 15.0, "SA"],
  ["CCO", 94.0, "LN"],
  ["CC(=O)O", 3.5, "MC"],
  ["c1ccccc1", 2.0, "CB"],
  ["c1ccccc1", 2.0, "CS"],
  ["CCCCO", 7.0, null],
];

/// The molecules to ask about: every molecule in the fixture, plus one nobody
/// sells.
export const MOLECULES = ["CCO", "CC(=O)O", "c1ccccc1", "CCCCO", "CCCCCCO"];

/// The answers the rules require of any arm reading this fixture, as
/// `[ppg, buyable, tie, unreadable]`. `source` is not here: for the tied
/// molecule it is the engine's row order, and the comparison excludes it on a
/// tie on every arm alike.
export const EXPECTED = {
  CCO: [15, true, false, false],
  "CC(=O)O": [3.5, true, false, false],
  c1ccccc1: [2, true, true, false],
  CCCCO: [0, false, false, true],
  CCCCCCO: [0, false, false, false],
};

const literal = ([smiles, ppg, source]) =>
  `('${smiles.replaceAll("'", "''")}', ${ppg}::DOUBLE, ${
    source === null ? "NULL" : `'${source}'`
  })`;

/// Write the fixture to `outPath`, using the blocking engine in `duckdbDir`
/// and the `catalogue.mjs` beside `fixture.mjs`.
export async function writeFixture(duckdbDir, outPath) {
  const { openParquet } = await import(new URL("./catalogue.mjs", import.meta.url).href);
  const duckdbModule = await import(pathToFileURL(resolve(duckdbDir, "duckdb.cjs")).href);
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
  const conn = db.connect();
  await openParquet((sql) => conn.query(sql));

  // A bare name, not a path: DuckDB writes into its own virtual filesystem and
  // `copyFileToBuffer` takes it from there, so nothing is written relative to
  // whatever directory the caller happened to be in.
  const inside = "fixture.parquet";
  conn.query(
    `COPY (SELECT * FROM (VALUES ${ROWS.map(literal).join(", ")}) ` +
      `AS t(smiles, ppg, source)) TO '${inside}' (FORMAT PARQUET, COMPRESSION ZSTD)`
  );
  writeFileSync(resolve(outPath), db.copyFileToBuffer(inside));
  conn.close();
  db.reset?.();
  return resolve(outPath);
}

// Run directly, it writes the catalogue and the molecules to ask about into a
// directory, under the names the page fetches them by.
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [duckdbDir, outDir] = process.argv.slice(2);
  if (!duckdbDir || !outDir) {
    console.error("usage: node fixture.mjs <duckdb dir> <out dir>");
    process.exit(2);
  }
  const written = await writeFixture(duckdbDir, resolve(outDir, "catalogue.parquet"));
  writeFileSync(resolve(outDir, "corpus.txt"), MOLECULES.join("\n") + "\n");
  console.error(
    `fixture: ${ROWS.length} rows, ${MOLECULES.length} molecules -> ${written}`
  );
}
