// Search live: a ported planner over the port's own expansions.
//
// usage: node search.mjs <dirs.json> <catalogue.parquet> <cases.jsonl> <out dir> [model]
//
// One case per line: `{ id, planner, target, options }`, the options as the
// planner's own `Request` spells them (flat, with `max_iterations`).
//
// Three files out:
//
// - answers.jsonl — the planner's `Answer` per case, as `mcts-run` and
//   `retro-star-run` write it.
// - requests.jsonl — the complete `Request` per case: the recording the live
//   services filled in. Replayed through the same runner it must give
//   answers.jsonl back; handed to upstream's planner as a world, it is the
//   comparison.
// - expansions.jsonl — per case, the recording behind each expansion.
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";

import { loadRuntime } from "./load.mjs";

const [dirsPath, cataloguePath, casesPath, outDir, modelArg] = process.argv.slice(2);
if (!dirsPath || !cataloguePath || !casesPath || !outDir) {
  console.error("usage: node search.mjs <dirs.json> <catalogue.parquet> <cases.jsonl> <out dir> [model]");
  process.exit(2);
}
const model = modelArg || "bkms_metabolic";
const dirs = { ...JSON.parse(readFileSync(resolve(dirsPath), "utf8")), cataloguePath };
const cases = readFileSync(resolve(casesPath), "utf8")
  .split("\n")
  .map((line) => line.trim())
  .filter((line) => line !== "" && !line.startsWith("#"))
  .map((line) => JSON.parse(line));

const runtime = await loadRuntime(dirs, { model });
console.error(`live: loaded ${JSON.stringify(runtime.timings)} ${JSON.stringify(runtime.versions)}`);

// MCTS's own values for the expansions it asks for.
const expandOptions = {
  backends: [
    { retro_backend: "template_relevance", retro_model_name: model, max_num_templates: 100, max_cum_prob: 0.995 },
  ],
  banned_chemicals: [],
  banned_reactions: [],
  use_fast_filter: true,
  filter_threshold: 0.75,
  rerank: "relevance_heuristic",
};

mkdirSync(resolve(outDir), { recursive: true });
const answers = [];
const requests = [];
const expansions = [];
for (const one of cases) {
  const started = Date.now();
  let line;
  try {
    const searched = await runtime.search(one.planner, one.target, one.options, expandOptions);
    answers.push(searched.text);
    requests.push(JSON.stringify(searched.request));
    expansions.push(JSON.stringify({ id: one.id, expansions: searched.expansions }));
    const payload = searched.answer.payload ?? {};
    line = {
      id: one.id,
      outcome: searched.answer.outcome,
      why: searched.answer.why,
      expansions: Object.keys(searched.expansions).length,
      rounds: searched.rounds,
      replay_ms: Math.round(searched.replayMs),
      total_ms: Date.now() - started,
      routes: payload.uds?.pathways?.length,
      stats: payload.stats,
    };
  } catch (error) {
    const why = `the live runtime failed: ${String(error?.message ?? error)}`;
    answers.push(JSON.stringify({ outcome: "refused", target: one.target, why }));
    requests.push(JSON.stringify({ target: one.target, options: one.options, recording: null }));
    expansions.push(JSON.stringify({ id: one.id, expansions: {} }));
    line = { id: one.id, outcome: "failed", why };
  }
  console.error(`live: ${JSON.stringify(line)}`);
}
writeFileSync(resolve(outDir, "answers.jsonl"), answers.join("\n") + "\n");
writeFileSync(resolve(outDir, "requests.jsonl"), requests.join("\n") + "\n");
writeFileSync(resolve(outDir, "expansions.jsonl"), expansions.join("\n") + "\n");
console.error(`live: spent ${JSON.stringify(runtime.services.spent)}`);
runtime.close();
