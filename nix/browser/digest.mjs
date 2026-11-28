// The candidate under node, digested exactly as the page digests it.
//
// usage: node digest.mjs <chem dir> <module dir> <onnx dir> <corpus>
//                        <logits.json> <out.json or ->
//
// Shares nix/browser/pipeline.mjs with the page, so the two runs differ in one
// thing only: the page computes its logits with ONNX Runtime Web, and this
// takes them from the file onnxruntime-python wrote. Equal digests therefore
// say the two backends agree over the converted graph — which is the one thing
// about the browser that could not be checked without a browser.
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

import { makeCandidate, digestInput, parseCorpus } from "./pipeline.mjs";

const [chemDir, moduleDir, onnxDir, corpusPath, logitsPath, outPath] =
  process.argv.slice(2);

const load = (path) => import(pathToFileURL(resolve(path)).href);

const { default: createChemModule } = await load(`${chemDir}/chem.mjs`);
const chem = await createChemModule();

const templRel = await load(`${moduleDir}/template_relevance/template_relevance.js`);
await templRel.default({
  module_or_path: readFileSync(
    resolve(moduleDir, "template_relevance/template_relevance_bg.wasm")
  ),
});

const meta = JSON.parse(readFileSync(`${onnxDir}/meta.json`, "utf8"));
const logits = JSON.parse(readFileSync(logitsPath, "utf8"));
const byCanonical = new Map(logits.cases.map((c) => [c.canonical, c]));

const candidate = makeCandidate({
  chem,
  templRel,
  templatesText: readFileSync(`${onnxDir}/templates.jsonl`, "utf8"),
  meta,
  logitsFor: (canonical) => {
    const found = byCanonical.get(canonical);
    if (!found) throw new Error(`${logitsPath} has no logits for ${canonical}`);
    return Float32Array.from(found.logits);
  },
});

const sha256 = (text) => createHash("sha256").update(text).digest("hex");

const cases = [];
for (const smiles of parseCorpus(readFileSync(corpusPath, "utf8"))) {
  const result = await candidate.run(smiles);
  cases.push({
    smiles,
    canonical: result.canonical,
    bits: result.bits ?? 0,
    templates: result.templates?.length ?? 0,
    precursors: result.precursors ?? 0,
    ranks: (result.ranks ?? []).join(","),
    sha: sha256(digestInput(result)),
  });
}

const digest = {
  rdkit_version: chem.rdkitVersion(),
  ort_version: `onnxruntime-python, logits from ${logitsPath}`,
  cases,
};
const text = JSON.stringify(digest, null, 2);
if (outPath && outPath !== "-") writeFileSync(outPath, text);
else process.stdout.write(`${text}\n`);
process.stderr.write(
  `${cases.length} molecules, corpus digest ${sha256(JSON.stringify(cases))}\n`
);
