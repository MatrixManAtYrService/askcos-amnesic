// The ported forward predictor, run over a corpus of reactants and recorded
// for comparison.
//
// usage: node run.mjs <runtime dir> <forward chem dir> <module dir> <weights dir> <corpus> <out.json> [as-it-was|nothing|recorded]
//
// What a page's worker does, under node: the forward predictor's own
// chemistry for the graph and the products, the wasm module for the two
// networks and the search between them, through `web/runtime/forward.mjs`,
// which is the code the page's gateway answers with. So what is recorded
// is what a request would be answered.
//
// Per line and model: the service's answer, or why it failed; how long it
// took; and what was read and picked, which is what a difference is traced
// with. The last argument says what a removed bond reads as
// (`nix/chem/forward.cpp`): as it was, which is the page's; as nothing; or
// as the machine the weights' probes were recorded on read it.
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [runtimeDir, chemDir, moduleDir, weightsDir, corpusPath, outPath, readsArg] = process.argv.slice(2);
if (!outPath) {
  console.error("usage: node run.mjs <runtime dir> <forward chem dir> <module dir> <weights dir> <corpus> <out.json> [as-it-was|nothing|recorded]");
  process.exit(2);
}
const meta = JSON.parse(readFileSync(`${weightsDir}/meta.json`, "utf8"));
const load = (path) => import(pathToFileURL(resolve(path)).href);
const { loadPredictor, REMOVED_READS_AS_IT_WAS } = await load(`${runtimeDir}/web/runtime/forward.mjs`);
const removedReadsAsItWas = {
  "as-it-was": true,
  nothing: false,
  recorded: meta.probes.removed_bond_reads_as_it_was,
}[readsArg || "as-it-was"] ?? REMOVED_READS_AS_IT_WAS;

const where = { module: moduleDir, forward: weightsDir, forwardChem: chemDir };
const started = performance.now();
const predictor = await loadPredictor({
  module: (kind, rel) => load(`${where[kind]}/${rel}`),
  bytes: async (kind, rel) => readFileSync(resolve(where[kind], rel)),
  text: async (kind, rel) => readFileSync(resolve(where[kind], rel), "utf8"),
}, { removedReadsAsItWas });
const loadMs = Math.round(performance.now() - started);

const corpus = readFileSync(corpusPath, "utf8")
  .split("\n")
  .map((line) => line.trim())
  .filter((line) => line && !line.startsWith("#"));

const ask = (model, reactants) => {
  const one = { model, reactants };
  const at = performance.now();
  try {
    one.results = predictor.predict(model, reactants);
  } catch (error) {
    one.failed = String(error?.message ?? error);
  }
  one.ms = Math.round(performance.now() - at);
  // Asked again, only to be written down: not in the time.
  if (one.results) {
    const { graph, picked } = predictor.stages(model, reactants);
    one.mapped = graph.mapped;
    one.atoms = graph.atoms;
    one.picked = picked.length;
    one.margins = predictor.margins(model, reactants);
  }
  return one;
};

const cases = [];
for (const model of meta.models) {
  for (const reactants of corpus) cases.push(ask(model, reactants));
}

// The probes travel with the weights: what upstream's own code answered for
// lines of this corpus, at the recording's RDKit. Held to them exactly only
// where this run's chemistry is that RDKit and reads a removed bond as that
// machine did; `nix/forward_wldn5`'s check is such a run.
const probes = { compared: 0, answered_both: 0, failed_both: 0, one_failed: 0, products_differ: 0, ties: 0, worst_prob: 0, worst_score: 0 };
for (const probe of JSON.parse(readFileSync(`${weightsDir}/probes.json`, "utf8")).probes) {
  const mine = cases.find((one) => one.model === probe.model && one.reactants === probe.reactants);
  if (!mine) continue;
  probes.compared += 1;
  if (probe.fails || mine.failed) {
    if (probe.fails && mine.failed) probes.failed_both += 1;
    else probes.one_failed += 1;
    continue;
  }
  probes.answered_both += 1;
  const [got, want] = [mine.results[0], probe.answer[0]];
  if (got.map((one) => one.outcome.smiles).join(" ") !== want.map((one) => one.outcome.smiles).join(" ")) {
    // Two candidates that are one molecule's two tautomers score alike but
    // for the order they were summed in, and which is ranked first, or kept
    // of two written alike, is that noise on either side. It moves almost
    // no probability: a tie is the same first product, and less than a
    // ten-thousandth of the probability on products the two lists do not
    // share or weigh differently. (Each candidate's products are held to
    // upstream's exactly by the chemistry's own check, and each score by
    // the crate's.)
    const mass = (rows) => new Map(rows.map((one) => [one.outcome.smiles, one.prob]));
    const [mine, theirs] = [mass(got), mass(want)];
    let moved = 0;
    for (const smiles of new Set([...mine.keys(), ...theirs.keys()])) {
      moved += Math.abs((mine.get(smiles) ?? 0) - (theirs.get(smiles) ?? 0));
    }
    const tied = got[0]?.outcome.smiles === want[0]?.outcome.smiles && moved < 1e-4;
    if (tied) probes.ties += 1;
    else probes.products_differ += 1;
    continue;
  }
  got.forEach((one, i) => {
    probes.worst_prob = Math.max(probes.worst_prob, Math.abs(one.prob - want[i].prob));
    probes.worst_score = Math.max(probes.worst_score, Math.abs(one.score - want[i].score));
  });
}

const answered = cases.filter((one) => one.results);
const times = answered.map((one) => one.ms).sort((a, b) => a - b);
writeFileSync(outPath, `${JSON.stringify({
  arm: "tab",
  models: predictor.models,
  weights_sha256: meta.weights_sha256,
  sha256: predictor.sha256,
  rdkit: predictor.rdkit,
  removed_bond_reads_as_it_was: removedReadsAsItWas,
  memory: predictor.memory,
  load_ms: loadMs,
  probes,
  cases,
}, null, 1)}\n`);
console.log(JSON.stringify({
  cases: cases.length,
  answered: answered.length,
  failed: cases.length - answered.length,
  rdkit: predictor.rdkit,
  load_ms: loadMs,
  ms_median: times[times.length >> 1],
  ms_most: times[times.length - 1],
  memory: predictor.memory,
  probes,
}));
