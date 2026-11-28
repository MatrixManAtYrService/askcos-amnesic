// What the candidate's own chemistry makes of a corpus.
//
// usage: node wasm_inputs.mjs <chem dir> <onnx dir> <corpus> <out.json>
//
// In a browser there is no native RDKit: the canonical SMILES and the
// fingerprint the network is fed both come from the WASM module. This records
// exactly that, so the logits the comparison uses are the logits the candidate
// would really get, computed from its own fingerprint.
//
// Writing it down separately also keeps the provenance visible: the comparison
// checks this file was produced by the same chem module it is testing, and
// compares these bits against the ones recorded inside upstream's environment.
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [chemDir, onnxDir, corpusPath, outPath] = process.argv.slice(2);

const { default: createChemModule } = await import(
  pathToFileURL(resolve(`${chemDir}/chem.mjs`)).href
);
const chem = await createChemModule();
const meta = JSON.parse(readFileSync(`${onnxDir}/meta.json`, "utf8"));

const cases = [];
for (const line of readFileSync(corpusPath, "utf8").split("\n")) {
  const smiles = line.trim();
  if (!smiles || smiles.startsWith("#")) continue;
  // The handler canonicalises before fingerprinting; canonSmiles does the
  // same double pass.
  const canonical = chem.canonSmiles(smiles, true);
  const bits = canonical
    ? chem.morganBits(canonical, meta.radius, meta.fp_size, meta.use_chirality)
    : null;
  cases.push({ smiles, canonical, bits: bits ?? [] });
  process.stderr.write(`${smiles}: ${(bits ?? []).length} bits set\n`);
}

writeFileSync(
  outPath,
  JSON.stringify({
    rdkit_version: chem.rdkitVersion(),
    radius: meta.radius,
    fp_size: meta.fp_size,
    use_chirality: meta.use_chirality,
    cases,
  })
);
process.stderr.write(`wrote ${cases.length} cases from WASM RDKit ${chem.rdkitVersion()}\n`);
