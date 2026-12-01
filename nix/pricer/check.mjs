// Build-time check of the pricer runner: a fixture catalogue, the real
// runner, and the answers it has to give.
//
// usage: node check.mjs <duckdb dir> <module dir> <runner dir>
//
// The fixture, the molecules and the answers they must produce all live in
// `fixture.mjs`, because the page's own check asks the same questions of the
// same file. What none of them check is that the fixture looks like the
// catalogue `askcos_verify.buyables` writes -- that is `catalogue_matches`'
// job, over all 739,719 rows, against Mongo. This is the smaller question:
// does the runner, the engine and the crate, wired together, answer the way
// the rules say.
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
const { MOLECULES, EXPECTED, writeFixture } = await load(`${runnerDir}/fixture.mjs`);

const work = mkdtempSync(join(tmpdir(), "pricer-check-"));
const fixture = await writeFixture(duckdbDir, join(work, "fixture.parquet"));

const corpus = join(work, "corpus.txt");
writeFileSync(corpus, MOLECULES.join("\n") + "\n");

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

check("one answer per molecule, in order", answers.map((a) => a.smiles), MOLECULES);

for (const answer of answers) {
  check(
    `${answer.smiles}: price, purchasable, tie, unreadable`,
    [answer.ppg, answer.buyable, answer.tie, answer.unreadable],
    EXPECTED[answer.smiles]
  );
}

// The cheapest vendor has to be named when there is only one cheapest vendor.
// On the tie it is the engine's row order, which no arm claims.
check("the cheapest vendor wins", answers.find((a) => a.smiles === "CCO").source, "SA");

if (failures) {
  console.log(`${failures} check(s) failed`);
  process.exit(1);
}
console.log(`pricer: ${answers.length} answers checked against the rules`);
