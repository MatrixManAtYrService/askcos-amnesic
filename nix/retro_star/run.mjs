// The ported Retro* planner, replayed over recorded callee answers.
//
// usage: node run.mjs <module dir> <requests.jsonl> <out.jsonl>
//
// One JSON request per line in, one JSON answer per line out, in the same
// order — the same format and the same kind of runner as `nix/mcts`'s, because
// the two planners answer in the same shape and the comparison reads them with
// one reader.
//
// No chemistry module, no weights, no inference backend: everything the
// planner would have asked a service for is in the request — including the
// ring counts, which are upstream's default value function. See
// `modules/retro_star/src/recorded.rs` for why the comparison is built that
// way.
import { closeSync, createReadStream, openSync, readFileSync, writeSync } from "node:fs";
import { createInterface } from "node:readline";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [moduleDir, requestsPath, outPath] = process.argv.slice(2);
if (!moduleDir || !requestsPath || !outPath) {
  console.error("usage: node run.mjs <module dir> <requests.jsonl> <out.jsonl>");
  process.exit(2);
}

const load = (path) => import(pathToFileURL(resolve(path)).href);
const retroStar = await load(`${moduleDir}/retro_star/retro_star.js`);
await retroStar.default({
  module_or_path: readFileSync(resolve(moduleDir, "retro_star/retro_star_bg.wasm")),
});

// Written as they come, not joined at the end: a sweep of one large search is
// hundreds of trees of megabytes each, and together they are longer than the
// longest string V8 will build.
const out = openSync(resolve(outPath), "w");
let answered = 0;
const answer = (text) => {
  writeSync(out, text + "\n");
  answered += 1;
};
const lines = createInterface({
  input: createReadStream(resolve(requestsPath)),
  crlfDelay: Infinity,
});

let line = 0;
for await (const text of lines) {
  line += 1;
  const trimmed = text.trim();
  if (!trimmed || trimmed.startsWith("#")) continue;
  try {
    answer(retroStar.retroStarRecorded(trimmed));
  } catch (error) {
    // A request the module refused to read at all. Recorded as an answer of
    // its own rather than thrown: a run that stopped early is otherwise
    // indistinguishable from a run that found nothing.
    let target = "";
    try {
      target = JSON.parse(trimmed).target ?? "";
    } catch {
      target = "";
    }
    answer(
      JSON.stringify({
        outcome: "unreadable_request",
        target,
        line,
        why: String(error?.message ?? error),
      })
    );
  }
}

closeSync(out);
console.error(`retro_star: ${answered} answer(s) -> ${outPath}`);
