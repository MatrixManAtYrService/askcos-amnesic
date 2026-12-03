// Answer a list of questions live, in the shapes a search's world holds.
//
// usage: node world.mjs <dirs.json> <catalogue.parquet> <asks.json> <out.json> [model]
//
// `asks.json` is `{ expand: [smiles...], price: [smiles...] }`; the answer is
// `{ expansions: { smiles: [results] }, price: { smiles: { ppg, properties } } }`,
// the expansions in upstream's result shape (`upstreamResults`).
//
// For `askcos_verify.crossed`: when upstream's planner, searching over the
// port's own recording, asks about a molecule the port's search never reached,
// this is what answers — the same services, asked one more question.
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

import { loadRuntime } from "./load.mjs";

const [dirsPath, cataloguePath, asksPath, outPath, modelArg] = process.argv.slice(2);
if (!dirsPath || !cataloguePath || !asksPath || !outPath) {
  console.error("usage: node world.mjs <dirs.json> <catalogue.parquet> <asks.json> <out.json> [model]");
  process.exit(2);
}
const model = modelArg || "bkms_metabolic";
const dirs = { ...JSON.parse(readFileSync(resolve(dirsPath), "utf8")), cataloguePath };
const asks = JSON.parse(readFileSync(resolve(asksPath), "utf8"));
const { upstreamResults } = await import(
  pathToFileURL(resolve(dirs.runtimeDir, "web/runtime/expand.mjs")).href
);

const runtime = await loadRuntime(dirs, { model });
const options = {
  backends: [
    { retro_backend: "template_relevance", retro_model_name: model, max_num_templates: 100, max_cum_prob: 0.995 },
  ],
  banned_chemicals: [],
  banned_reactions: [],
  use_fast_filter: true,
  filter_threshold: 0.75,
  rerank: "relevance_heuristic",
};

const out = { expansions: {}, price: {} };
for (const smiles of asks.expand ?? []) {
  out.expansions[smiles] = upstreamResults(await runtime.expand(smiles, options)) ?? [];
}
const priced = asks.price ?? [];
if (priced.length > 0) {
  const answers = await runtime.services.prices(priced);
  priced.forEach((smiles, i) => {
    const { ppg, source } = answers[i];
    out.price[smiles] = { ppg, properties: ppg ? { source } : null };
  });
}
writeFileSync(resolve(outPath), JSON.stringify(out));
console.error(
  `live: answered ${Object.keys(out.expansions).length} expansion(s) and ${priced.length} price(s)`
);
runtime.close();
