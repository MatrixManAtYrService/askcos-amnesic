// Build-time check of the pricer runner: a fixture catalogue, the real
// runner, and the answers it has to give.
//
// usage: node check.mjs <duckdb dir> <module dir> <runner dir>
//
// The fixture is written **by DuckDB itself**, with `COPY ... TO ... (FORMAT
// PARQUET)`, so the check needs no committed binary and no second Parquet
// writer. What it does not check is that this file looks like the one
// `askcos_verify.buyables` writes -- that is `catalogue_matches`' job, over
// all 739,719 rows, against Mongo. This is the smaller question: does the
// runner, the engine and the crate, wired together, answer the way the rules
// say.
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [duckdbDir, moduleDir, runnerDir] = process.argv.slice(2);
if (!duckdbDir || !moduleDir || !runnerDir) {
  console.error("usage: node check.mjs <duckdb dir> <module dir> <runner dir>");
  process.exit(2);
}

const load = (path) => import(pathToFileURL(resolve(path)).href);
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
const conn = db.connect();
// The fixture is Parquet too, so the check needs the extension before it can
// write one -- which also means this check fails if the pinned extension ever
// stops being found, rather than quietly downloading one.
const { openParquet } = await load(`${runnerDir}/catalogue.mjs`);
openParquet(conn);

// Six rows and five molecules, each one there to make a different answer
// happen: two vendors at different prices, one vendor only, a tie between two
// vendors at the cheapest price, and a row with no source at all -- which
// upstream's `PricerResponse` refuses, so the molecule comes back
// unpurchasable even though a price is sitting right there.
const rows = [
  ["CCO", 15.0, "SA"],
  ["CCO", 94.0, "LN"],
  ["CC(=O)O", 3.5, "MC"],
  ["c1ccccc1", 2.0, "CB"],
  ["c1ccccc1", 2.0, "CS"],
  ["CCCCO", 7.0, null],
];
const literal = ([smiles, ppg, source]) =>
  `('${smiles.replaceAll("'", "''")}', ${ppg}::DOUBLE, ${
    source === null ? "NULL" : `'${source}'`
  })`;

const work = mkdtempSync(join(tmpdir(), "pricer-check-"));
const fixture = join(work, "fixture.parquet");
conn.query(
  `COPY (SELECT * FROM (VALUES ${rows.map(literal).join(", ")}) ` +
    `AS t(smiles, ppg, source)) TO 'fixture.parquet' (FORMAT PARQUET, COMPRESSION ZSTD)`
);
writeFileSync(fixture, db.copyFileToBuffer("fixture.parquet"));
conn.close();

const corpus = join(work, "corpus.txt");
const molecules = ["CCO", "CC(=O)O", "c1ccccc1", "CCCCO", "CCCCCCO"];
writeFileSync(corpus, molecules.join("\n") + "\n");

const answersPath = join(work, "answers.jsonl");
execFileSync(
  process.execPath,
  [resolve(runnerDir, "run.mjs"), duckdbDir, moduleDir, fixture, corpus, answersPath],
  { stdio: ["ignore", "inherit", "inherit"] }
);

const answers = readFileSync(answersPath, "utf8")
  .split("\n")
  .filter((line) => line !== "")
  .map((line) => JSON.parse(line));

let failures = 0;
const check = (name, got, want) => {
  if (JSON.stringify(got) !== JSON.stringify(want)) {
    failures += 1;
    console.log(`FAIL ${name}\n  got  ${JSON.stringify(got)}\n  want ${JSON.stringify(want)}`);
  }
};

check("one answer per molecule, in order", answers.map((a) => a.smiles), molecules);

const by = new Map(answers.map((a) => [a.smiles, a]));
check("the cheapest vendor wins", [by.get("CCO").ppg, by.get("CCO").source], [15, "SA"]);
check("a single vendor answers", [by.get("CC(=O)O").ppg, by.get("CC(=O)O").source], [3.5, "MC"]);
// Which of the two tied vendors answered is the engine's row order, which is
// why `source` is excluded from the claim for a tied molecule on every arm
// alike. That it *is* a tie is claimed.
check("a tie is reported as one", [by.get("c1ccccc1").ppg, by.get("c1ccccc1").tie], [2, true]);
check(
  "a row with no source is a miss, and says why",
  [by.get("CCCCO").ppg, by.get("CCCCO").buyable, by.get("CCCCO").unreadable],
  [0, false, true]
);
check(
  "a molecule nobody sells is a plain miss",
  [by.get("CCCCCCO").ppg, by.get("CCCCCCO").rows, by.get("CCCCCCO").unreadable],
  [0, 0, false]
);

if (failures) {
  console.log(`${failures} check(s) failed`);
  process.exit(1);
}
console.log(`pricer: ${answers.length} answers checked against the rules`);
