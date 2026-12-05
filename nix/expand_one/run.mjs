// The ported expand_one, replayed over recorded callee answers.
//
// usage: node run.mjs <module dir> <requests.jsonl> <out.jsonl>
//
// One JSON request per line in, one JSON answer per line out, in the same
// order. Lines rather than one array because a recording of a hundred
// expansions carries every retro result, every plausibility and every price,
// which is megabytes; a line at a time means the runner never holds more than
// one expansion and a truncated output file is still readable up to where it
// stopped.
//
// No chemistry module and no weights here, unlike `nix/scscore/run.mjs`. That
// is the point of the recording: every answer this port would have asked a
// service for is in the request, so what runs is the orchestration and
// nothing else. See `modules/expand_one/src/recorded.rs` for why the
// comparison is built that way.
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
const expandOne = await load(`${moduleDir}/expand_one/expand_one.js`);
await expandOne.default({
  module_or_path: readFileSync(resolve(moduleDir, "expand_one/expand_one_bg.wasm")),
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
    answers.push(expandOne.expandRecorded(trimmed));
  } catch (error) {
    // A request the module refused to read at all. Recorded as an answer of
    // its own rather than thrown: one unreadable line should not cost the
    // other ninety-nine, and a run that stopped early is indistinguishable
    // from a run that found nothing.
    let smiles = "";
    try {
      smiles = JSON.parse(trimmed).smiles ?? "";
    } catch {
      smiles = "";
    }
    answers.push(
      JSON.stringify({
        outcome: "unreadable_request",
        smiles,
        line,
        why: String(error?.message ?? error),
      })
    );
  }
}

writeFileSync(resolve(outPath), answers.join("\n") + "\n");
console.error(`expand_one: ${answers.length} answer(s) -> ${outPath}`);
