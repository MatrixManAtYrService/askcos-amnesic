// Replay a state file with nothing loaded but the ported crates.
//
// usage: node replay.mjs <dirs.json> <state.json> [out.json] [answers.jsonl]
//
// A state file saved by a tab holds, for every search and every expansion,
// the recording it was answered from and the hash of the answer. This runs
// each recording through the crate that made it, with no model, no catalogue
// and no chemistry module, and says what it replays to.
//
// It is the other half of the tab's own digest: the tab says what it
// answered, this says what the file answers, and they have to be the same
// name. It exits 1 if any row replays to something else, or is short.
//
// With `answers.jsonl`, the planner's answers from another arm one a line, it
// also names each of those by content (`line_hashes`), so that whoever is
// comparing arms compares names made in one place.
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

import { nodeIo } from "./load.mjs";

const [dirsPath, statePath, outPath, answersPath] = process.argv.slice(2);
if (!dirsPath || !statePath) {
  console.error("usage: node replay.mjs <dirs.json> <state.json> [out.json] [answers.jsonl]");
  process.exit(2);
}
const dirs = JSON.parse(readFileSync(resolve(dirsPath), "utf8"));
const load = (path) => import(pathToFileURL(resolve(path)).href);
const { assembleModules, plannersOf } = await load(`${dirs.runtimeDir}/web/runtime/assemble.mjs`);
const { replayStore, rowsOf, digestOf, answerHash } = await load(`${dirs.runtimeDir}/web/runtime/gateway.mjs`);
const { loadStore } = await load(`${dirs.runtimeDir}/amnesic/state.mjs`);

const { store } = loadStore(readFileSync(resolve(statePath), "utf8"));
const modules = await assembleModules(nodeIo(dirs), ["expand_one", "mcts", "retro_star"]);
const started = Date.now();
const replayed = await replayStore(store, { planners: plannersOf(modules), expandOne: modules.expand_one });
const report = {
  digest: replayed.digest,
  saved_digest: await digestOf(rowsOf(store)),
  searches: store.keys("searches").length,
  expansions: store.keys("expansions").length,
  problems: replayed.problems,
  rows: replayed.rows.map((row) => {
    const held = store.get(row.table, row.key);
    return row.table === "searches"
      ? { ...row, planner: held.planner, target: held.request.target, ms: held.ms, rounds: held.rounds, replay_ms: held.replay_ms }
      : row;
  }),
  ms: Date.now() - started,
  build: store.build,
  datasets: store.datasets,
};
if (answersPath) {
  report.line_hashes = [];
  for (const line of readFileSync(resolve(answersPath), "utf8").split("\n")) {
    if (line.trim() !== "") report.line_hashes.push(await answerHash(line));
  }
}
const text = JSON.stringify(report, null, 1) + "\n";
if (outPath && outPath !== "-") writeFileSync(resolve(outPath), text);
else process.stdout.write(text);
for (const problem of report.problems) console.error(`replay: ${problem}`);
console.error(
  `replay: ${report.searches} search(es), ${report.expansions} expansion(s), ` +
    `${report.problems.length} problem(s), digest ${report.digest} in ${report.ms} ms`
);
process.exit(report.problems.length === 0 && report.digest === report.saved_digest ? 0 : 1);
