// The ported condition recommender, run over a corpus of reactions and
// recorded for comparison.
//
// usage: node run.mjs <runtime dir> <chem dir> <module dir> <weights dir> <corpus> <out.json> [n]
//
// What a page does, under node: the Emscripten chemistry for the two
// fingerprints, the wasm module for the network and the search around it,
// through `web/runtime/context.mjs`, which is the code the page's gateway
// answers with. So what is recorded is what a request would be answered.
//
// Per reaction: the answer of each of the two routes, or why it failed (as
// upstream's route fails: unreadable, not a reaction, or a tie); the
// eighteen combinations before they are named and cut, which is what a
// difference is traced with; and how close two candidates of one head came,
// since each head's choice is a decision a small difference could turn.
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [runtimeDir, chemDir, moduleDir, weightsDir, corpusPath, outPath, countArg] = process.argv.slice(2);
if (!outPath) {
  console.error("usage: node run.mjs <runtime dir> <chem dir> <module dir> <weights dir> <corpus> <out.json> [n]");
  process.exit(2);
}
const count = countArg === undefined ? 10 : Number(countArg);

const load = (path) => import(pathToFileURL(resolve(path)).href);
const { loadRecommender, makeConditions, reactionBits } = await load(`${runtimeDir}/web/runtime/context.mjs`);
const chem = await (await load(`${chemDir}/chem.mjs`)).default();

const where = { module: moduleDir, context: weightsDir };
const { recommender, params, sha256 } = await loadRecommender({
  module: (kind, rel) => load(`${where[kind]}/${rel}`),
  bytes: async (kind, rel) => readFileSync(resolve(where[kind], rel)),
  text: async (kind, rel) => readFileSync(resolve(where[kind], rel), "utf8"),
});
const conditions = makeConditions({
  model: async () => ({
    params,
    uncleaned: (...args) => recommender.uncleaned(...args),
    cleaned: (...args) => recommender.cleaned(...args),
  }),
  bitsOf: async (smiles, given) => reactionBits(chem, given, smiles),
});

const corpus = readFileSync(corpusPath, "utf8")
  .split("\n")
  .map((line) => line.trim())
  .filter((line) => line && !line.startsWith("#"));

const answer = async (work) => {
  try {
    return { result: (await work()).result };
  } catch (error) {
    return { failed: String(error?.message ?? error) };
  }
};

const cases = [];
for (const reaction of corpus) {
  const one = { reaction };
  one.uncleaned = await answer(() => conditions.uncleaned({ smiles: reaction, n_conditions: count, with_smiles: false, return_scores: true }));
  one.cleaned = await answer(() => conditions.cleaned({ smiles: reaction, reagents: [], n_conditions: count }));
  try {
    const bits = reactionBits(chem, params, reaction);
    one.product_bits = bits.product;
    one.reactant_bits = bits.reactants;
    one.combos = JSON.parse(recommender.combos(Uint32Array.from(bits.product), Uint32Array.from(bits.reactants)));
  } catch (error) {
    one.combos = null;
  }
  cases.push(one);
}

// The probes travel with the weights: answering them here says whether this
// arm's arithmetic, under wasm, is the arithmetic the weights were
// converted with.
const probes = { compared: 0, choices_differ: 0, worst_score: 0, worst_temperature: 0 };
for (const probe of JSON.parse(readFileSync(`${weightsDir}/probes.json`, "utf8")).probes) {
  if (!probe.combos) continue;
  const got = JSON.parse(recommender.combos(Uint32Array.from(probe.product_bits), Uint32Array.from(probe.reactant_bits)));
  probes.compared += 1;
  got.forEach((mine, i) => {
    const theirs = probe.combos[i];
    if (mine.slice(0, 5).join() !== theirs.slice(0, 5).join()) probes.choices_differ += 1;
    probes.worst_temperature = Math.max(probes.worst_temperature, Math.abs(mine[5] - theirs[5]));
    probes.worst_score = Math.max(probes.worst_score, Math.abs(mine[6] - theirs[6]) / theirs[6]);
  });
}

const meta = JSON.parse(readFileSync(`${weightsDir}/meta.json`, "utf8"));
writeFileSync(outPath, `${JSON.stringify({
  arm: "tab",
  fp_len: meta.fp_len,
  fp_radius: meta.fp_radius,
  use_chirality: meta.use_chirality,
  use_features: meta.use_features,
  n_conditions: count,
  weights_sha256: meta.weights_sha256,
  sha256,
  rdkit: chem.rdkitVersion(),
  probes,
  cases,
}, null, 1)}\n`);
console.log(JSON.stringify({
  cases: cases.length,
  answered: cases.filter((one) => one.uncleaned.result).length,
  failed: cases.filter((one) => one.uncleaned.failed).length,
  probes,
}));
