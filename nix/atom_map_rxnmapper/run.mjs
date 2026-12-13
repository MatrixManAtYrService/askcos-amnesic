// The ported atom mapper, run over a corpus of reactions and recorded for
// comparison.
//
// usage: node run.mjs <runtime dir> <mapper chem dir> <module dir> <weights dir> <ort dir> <corpus> <out.json> [recording.json]
//
// What a page's worker does, under node: the mapper's own chemistry, the
// wasm module for the tokenizer and the mapping, and ONNX Runtime Web's
// CPU-WASM build for the network, through `web/runtime/mapper.mjs`, which
// is the code the page answers with. So what is recorded is what a request
// would be answered, by the inference backend a tab has.
//
// The corpus is `reactants>>product` a line, as `expand_one` writes a
// reaction. A run of lines with one product is an expansion: mapped
// together, as one request's precursors are, and then asked for the
// target's reacting atoms as `expand_one` asks.
//
// With a recording (`nix/golden/record_atom_map.py` and its second half),
// each case is held to what upstream's own interpreters answered for the
// same line, stage by stage, and the differences counted.
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [runtimeDir, chemDir, moduleDir, weightsDir, ortDir, corpusPath, outPath, recordingPath] = process.argv.slice(2);
if (!outPath) {
  console.error("usage: node run.mjs <runtime dir> <mapper chem dir> <module dir> <weights dir> <ort dir> <corpus> <out.json> [recording.json]");
  process.exit(2);
}
const load = (path) => import(pathToFileURL(resolve(path)).href);
const { loadMapper } = await load(`${runtimeDir}/web/runtime/mapper.mjs`);

const where = { module: moduleDir, mapper: weightsDir, mapperChem: chemDir, ort: resolve(ortDir, "dist") };
const started = performance.now();
const mapper = await loadMapper({
  module: (kind, rel) => load(`${where[kind]}/${rel}`),
  bytes: async (kind, rel) => readFileSync(resolve(where[kind], rel)),
  text: async (kind, rel) => readFileSync(resolve(where[kind], rel), "utf8"),
  ortWasmPaths: `${pathToFileURL(where.ort).href}/`,
});
const loadMs = Math.round(performance.now() - started);

const corpus = readFileSync(corpusPath, "utf8")
  .split("\n")
  .map((line) => line.trim())
  .filter((line) => line && !line.startsWith("#"));

// Expansions: runs of lines with one target.
const expansions = [];
for (const given of corpus) {
  const target = given.split(">>").at(-1);
  const last = expansions.at(-1);
  if (last && last.target === target) last.lines.push(given);
  else expansions.push({ target, lines: [given] });
}

const cases = [];
const times = [];
for (const { target, lines } of expansions) {
  const at = performance.now();
  const stages = await mapper.stages(lines);
  const mapMs = performance.now() - at;
  let expanded;
  let raised = null;
  try {
    expanded = mapper.reactingFrom(target, stages.map((one) => one?.mapped_rxn ?? null));
  } catch (error) {
    raised = String(error?.message ?? error);
  }
  times.push({ reactions: lines.length, ms: Math.round(performance.now() - at) });
  lines.forEach((given, i) => {
    const one = { given, ms: Math.round(mapMs / lines.length), ...(stages[i] ?? { failed: true }) };
    one.expand = raised ? { raised } : expanded[i];
    cases.push(one);
  });
}

// -- against upstream's own answers -------------------------------------------------
let compared = null;
if (recordingPath) {
  const recording = JSON.parse(readFileSync(recordingPath, "utf8"));
  const theirs = new Map(recording.cases.map((one) => [one.given, one]));
  compared = {
    recording: recording.versions,
    cases: 0,
    answered_both: 0,
    failed_both: 0,
    one_failed: 0,
    reaction_differs: 0,
    ids_differ: 0,
    vector_differs: 0,
    mapped_rxn_differs: 0,
    worst_confidence: 0,
    worst_atom_confidence: 0,
    least_margin: null,
    reacting_atoms_differ: 0,
    mapped_smiles_respelled: 0,
    mapped_smiles_differ: 0,
    raised_one_side: 0,
    differing: [],
  };
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  for (const mine of cases) {
    const want = theirs.get(mine.given);
    if (!want) continue;
    compared.cases += 1;
    const [failedHere, failedThere] = [Boolean(mine.failed), !("mapped_rxn" in want)];
    if (failedHere || failedThere) {
      if (failedHere && failedThere) compared.failed_both += 1;
      else {
        compared.one_failed += 1;
        compared.differing.push({ given: mine.given, what: "one failed", here: failedHere, there: failedThere });
      }
      continue;
    }
    compared.answered_both += 1;
    const differs = [];
    if (mine.reaction !== want.reaction) { compared.reaction_differs += 1; differs.push("reaction"); }
    if (!same(mine.ids, want.ids)) { compared.ids_differ += 1; differs.push("ids"); }
    if (!same(mine.vector, want.vector)) { compared.vector_differs += 1; differs.push("vector"); }
    // What the service answers, which is the batched call's.
    if (mine.mapped_rxn !== want.batched) { compared.mapped_rxn_differs += 1; differs.push("mapped_rxn"); }
    if (same(mine.vector, want.vector)) {
      compared.worst_confidence = Math.max(compared.worst_confidence, Math.abs(mine.confidence - want.confidence));
      mine.confidences.forEach((value, i) => {
        compared.worst_atom_confidence = Math.max(compared.worst_atom_confidence, Math.abs(value - want.confidences[i]));
      });
    }
    if (mine.margin !== null && (compared.least_margin === null || mine.margin < compared.least_margin)) {
      compared.least_margin = mine.margin;
    }
    const [here, there] = [mine.expand, want.expand];
    if (there) {
      if (Boolean(here.raised) !== Boolean(there.raised)) { compared.raised_one_side += 1; differs.push("raised"); }
      else if (!here.raised) {
        if (!same(here.reacting_atoms, there.reacting_atoms)) { compared.reacting_atoms_differ += 1; differs.push("reacting_atoms"); }
        if (here.mapped_smiles !== there.mapped_smiles) {
          // `expand_one` writes this with its own RDKit, a later release
          // than the mapper's, and this build with the mapper's. The same
          // molecules with the same atoms numbered the same, written in
          // another order, is that and is counted apart from a difference:
          // both are read and written again by one RDKit, and are then
          // one string or are not.
          const [mine, theirs] = [mapper.respell(here.mapped_smiles), mapper.respell(there.mapped_smiles)];
          const respelled = mine !== null && mine === theirs;
          if (respelled) { compared.mapped_smiles_respelled += 1; differs.push("mapped_smiles respelled"); }
          else { compared.mapped_smiles_differ += 1; differs.push("mapped_smiles"); }
        }
      }
    }
    if (differs.length) compared.differing.push({ given: mine.given, what: differs, margin: mine.margin });
  }
}

const answered = cases.filter((one) => !one.failed);
const perReaction = cases.map((one) => one.ms).sort((a, b) => a - b);
const tokens = answered.map((one) => one.ids.length).sort((a, b) => a - b);
const summary = {
  cases: cases.length,
  answered: answered.length,
  failed: cases.length - answered.length,
  expansions: expansions.length,
  rdkit: mapper.rdkit,
  ort: mapper.ort,
  load_ms: loadMs,
  ms_a_reaction_median: perReaction[perReaction.length >> 1],
  ms_a_reaction_most: perReaction.at(-1),
  tokens_median: tokens[tokens.length >> 1],
  tokens_most: tokens.at(-1),
  memory: mapper.memory,
};
writeFileSync(outPath, `${JSON.stringify({ arm: "tab", sha256: mapper.sha256, ...summary, compared, times, cases }, null, 1)}\n`);
console.log(JSON.stringify({ ...summary, compared: compared && { ...compared, differing: compared.differing.length } }));
