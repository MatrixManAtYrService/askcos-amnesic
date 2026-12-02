// The ported tree search, replayed over recorded callee answers.
//
// usage: node run.mjs <module dir> <requests.jsonl> <out.jsonl>
//
// One JSON request per line in, one JSON answer per line out, in the same
// order. A tree search is one request where an expansion run is a hundred, so
// the line format buys less here than it does for `expand_one` — but it is the
// same format, read by the same kind of runner, and a comparison that wants
// several targets in one go gets it for nothing.
//
// No chemistry module, no weights, no inference backend: everything the search
// would have asked a service for is in the request. See
// `modules/mcts/src/recorded.rs` for why the comparison is built that way.
import { createReadStream, readFileSync, writeFileSync } from "node:fs";
import { createInterface } from "node:readline";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [moduleDir, requestsPath, outPath] = process.argv.slice(2);
if (!moduleDir || !requestsPath || !outPath) {
  console.error("usage: node run.mjs <module dir> <requests.jsonl> <out.jsonl>");
  process.exit(2);
}

const load = (path) => import(pathToFileURL(resolve(path)).href);
const mcts = await load(`${moduleDir}/mcts/mcts.js`);
await mcts.default({
  module_or_path: readFileSync(resolve(moduleDir, "mcts/mcts_bg.wasm")),
});

const answers = [];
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
    answers.push(mcts.searchRecorded(trimmed));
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
    answers.push(
      JSON.stringify({
        outcome: "unreadable_request",
        target,
        line,
        why: String(error?.message ?? error),
      })
    );
  }
}

writeFileSync(resolve(outPath), answers.join("\n") + "\n");
console.error(`mcts: ${answers.length} answer(s) -> ${outPath}`);
