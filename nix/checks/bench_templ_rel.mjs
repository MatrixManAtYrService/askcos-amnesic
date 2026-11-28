// Measure the candidate's template relevance speed, excluding inference.
//
// usage: node bench_templ_rel.mjs <chem dir> <module dir> <onnx dir> <logits.json>
//
// Reports, per molecule, the time to rank templates and apply them with
// rdchiral_cpp under WASM. Logits are precomputed, so this is the cost of
// chemistry plus bookkeeping — the part the spike measured at 5 to 6 seconds
// per query with pure-Python rdchiral.
//
// First and second passes are reported separately: the first includes
// per-template SMARTS parsing that a real deployment would cache.

import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [chemDir, moduleDir, onnxDir, logitsPath] = process.argv.slice(2);
const load = async (path) => import(pathToFileURL(resolve(path)).href);

const { default: createChemModule } = await load(`${chemDir}/chem.mjs`);
const chem = await createChemModule();
const templRel = await load(`${moduleDir}/template_relevance/template_relevance.js`);
await templRel.default({
  module_or_path: readFileSync(
    resolve(moduleDir, "template_relevance/template_relevance_bg.wasm")
  ),
});

const loadStart = performance.now();
const set = new templRel.TemplateSet(readFileSync(`${onnxDir}/templates.jsonl`, "utf8"));
const loadMs = performance.now() - loadStart;
console.log(`loaded ${set.length} templates in ${loadMs.toFixed(0)} ms`);

const logits = JSON.parse(readFileSync(logitsPath, "utf8"));

const apply = (smarts, product) => {
  const template = new chem.Template(smarts);
  const reactants = new chem.Product(product);
  try {
    return template.run(reactants, false, true);
  } finally {
    template.delete();
    reactants.delete();
  }
};

const run = (c) => {
  const started = performance.now();
  const result = JSON.parse(
    set.predict(c.canonical, Float32Array.from(c.logits), "{}", apply)
  );
  return { ms: performance.now() - started, precursors: result.reactants.length };
};

let total = 0;
const times = [];
for (const c of logits.cases) {
  const cold = run(c);
  const warm = run(c);
  times.push(warm.ms);
  total += warm.ms;
  console.log(
    `${warm.ms.toFixed(0).padStart(6)} ms  (first ${cold.ms.toFixed(0)} ms)  ` +
      `${String(warm.precursors).padStart(4)} precursors  ${c.smiles}`
  );
}

times.sort((a, b) => a - b);
const median = times[Math.floor(times.length / 2)];
console.log(
  `\n${logits.cases.length} molecules: median ${median.toFixed(0)} ms, ` +
    `mean ${(total / times.length).toFixed(0)} ms, ` +
    `min ${times[0].toFixed(0)} ms, max ${times[times.length - 1].toFixed(0)} ms`
);
