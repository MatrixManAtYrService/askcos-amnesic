// Expand a corpus live: the port's own models, chemistry and catalogue.
//
// usage: node expand.mjs <dirs.json> <catalogue.parquet> <corpus.txt> <answers.jsonl> <callees.jsonl> [model]
//
// Two files out, shaped like the two the replay arm already reads:
//
// - answers.jsonl — one `modules/expand_one` `Answer` per molecule, the format
//   `expand-one-run` writes, so `askcos_verify.expansions.read_port` reads it.
// - callees.jsonl — one `Request` per molecule: the options and the recording
//   the live services filled in. The format upstream's recorder writes, so the
//   two can be laid side by side answer for answer, and so this file replayed
//   through `expand-one-run` must give answers.jsonl back.
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";

import { loadRuntime } from "./load.mjs";

const [dirsPath, cataloguePath, corpusPath, answersPath, calleesPath, modelArg] =
  process.argv.slice(2);
if (!dirsPath || !cataloguePath || !corpusPath || !answersPath || !calleesPath) {
  console.error(
    "usage: node expand.mjs <dirs.json> <catalogue.parquet> <corpus.txt> <answers.jsonl> <callees.jsonl> [model]"
  );
  process.exit(2);
}
const model = modelArg || "bkms_metabolic";
const dirs = { ...JSON.parse(readFileSync(resolve(dirsPath), "utf8")), cataloguePath };

const molecules = readFileSync(resolve(corpusPath), "utf8")
  .split("\n")
  .map((line) => line.trim())
  .filter((line) => line !== "" && !line.startsWith("#"));

const runtime = await loadRuntime(dirs, { model });
console.error(`live: loaded ${JSON.stringify(runtime.timings)} ${JSON.stringify(runtime.versions)}`);

// MCTS's own values on the search path, as `nix/golden/record_expand_one.py`
// drives upstream with.
const options = {
  backends: [
    {
      retro_backend: "template_relevance",
      retro_model_name: model,
      max_num_templates: 100,
      max_cum_prob: 0.995,
    },
  ],
  banned_chemicals: [],
  banned_reactions: [],
  use_fast_filter: true,
  filter_threshold: 0.75,
  rerank: "relevance_heuristic",
};

const answers = [];
const callees = [];
const times = [];
let rounds = 0;
for (const smiles of molecules) {
  const started = Date.now();
  try {
    const expanded = await runtime.expand(smiles, options);
    answers.push(expanded.text);
    callees.push(JSON.stringify(expanded.request));
    rounds += expanded.rounds;
  } catch (error) {
    // One molecule the runtime could not expand does not cost the rest, and
    // is written down as itself rather than as an expansion of nothing.
    // Spelled as a refusal, which is the kind the comparison already reads as
    // "this arm did not answer"; the reason says it was the runtime's.
    answers.push(
      JSON.stringify({
        outcome: "refused",
        smiles,
        why: `the live runtime failed: ${String(error?.message ?? error)}`,
      })
    );
    callees.push(JSON.stringify({ smiles, options, recording: null }));
  }
  times.push(Date.now() - started);
}

writeFileSync(resolve(answersPath), answers.join("\n") + "\n");
writeFileSync(resolve(calleesPath), callees.join("\n") + "\n");

const sorted = [...times].sort((a, b) => a - b);
const outcomes = {};
for (const line of answers) {
  const outcome = JSON.parse(line).outcome;
  outcomes[outcome] = (outcomes[outcome] ?? 0) + 1;
}
console.error(
  `live: ${molecules.length} molecule(s) ${JSON.stringify(outcomes)}, ${rounds} round(s); ` +
    `per molecule median ${sorted[sorted.length >> 1]} ms, max ${sorted[sorted.length - 1]} ms`
);
console.error(`live: spent ${JSON.stringify(runtime.services.spent)}`);
runtime.close();
