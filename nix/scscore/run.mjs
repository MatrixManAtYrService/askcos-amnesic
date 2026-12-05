// The ported scscore, run over a corpus, recorded for comparison.
//
// usage: node run.mjs <chem dir> <module dir> <weights dir> <corpus> <out.json>
//
// Loads the same two things a browser would — the Emscripten chemistry module
// for fingerprints and the wasm-bindgen scscore module for the arithmetic —
// under node, because nothing here needs a DOM and a node run is seconds. The
// browser page is the next step and will share this file's shape.
//
// Two things are recorded per molecule and not one. The score is the answer;
// the fingerprint is what the answer was computed from, and recording it is
// what makes a difference attributable. Upstream's service returns only a
// score, so when the scores differ the fingerprint is the first place to
// look — and `probes` (fingerprints whose scores come from upstream's own
// arithmetic, in the weights derivation) says whether the arithmetic is even
// in question.
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [chemDir, moduleDir, weightsDir, corpusPath, outPath] = process.argv.slice(2);

const load = (path) => import(pathToFileURL(resolve(path)).href);

const { default: createChemModule } = await load(`${chemDir}/chem.mjs`);
const chem = await createChemModule();

const scscore = await load(`${moduleDir}/scscore/scscore.js`);
await scscore.default({
  module_or_path: readFileSync(resolve(moduleDir, "scscore/scscore_bg.wasm")),
});

const meta = JSON.parse(readFileSync(`${weightsDir}/meta.json`, "utf8"));
const scorer = new scscore.Scorer(
  readFileSync(`${weightsDir}/meta.json`, "utf8"),
  readFileSync(`${weightsDir}/weights.bin`)
);

// The fingerprint, as upstream computes it: radius and width and chirality
// from meta.json rather than restated here, so a re-converted model cannot
// end up scored through the wrong fingerprint.
const bitsOf = (smiles) => {
  const canonical = chem.canonSmiles(smiles, true);
  if (!canonical) return null;
  const bits = chem.morganBits(canonical, meta.fp_radius, meta.fp_len, meta.use_chirality);
  return bits ? { canonical, bits: Array.from(bits) } : null;
};

const dense = (bits) => {
  const fp = new Float32Array(meta.fp_len);
  for (const bit of bits) fp[bit] = 1;
  return fp;
};

const corpus = readFileSync(corpusPath, "utf8")
  .split("\n")
  .map((line) => line.trim())
  .filter((line) => line && !line.startsWith("#"));

const cases = [];
for (const smiles of corpus) {
  // Per component, because upstream scores a mixture by its hardest part and
  // the comparison wants the parts visible rather than a maximum nobody can
  // check. The whole-molecule score is taken through the crate, which applies
  // upstream's rule itself.
  const components = {};
  for (const part of smiles.split(".")) {
    const found = bitsOf(part);
    components[part] = found
      ? { canonical: found.canonical, bits: found.bits, score: scorer.score(dense(found.bits)) }
      : { canonical: "", bits: [], score: 0 };
  }
  const score = scorer.scoreSmiles(smiles, (part) => {
    const found = bitsOf(part);
    return found ? dense(found.bits) : null;
  });
  cases.push({ smiles, score, components });
}

// The probes travel with the weights: scoring them here says whether this
// arm's arithmetic is the arithmetic the weights were checked against. Under
// wasm the accumulation order differs from the native crate's and from
// upstream's BLAS, so this number is expected to be small and not zero, and
// recording it is the point.
let probeWorst = 0;
const probesPath = `${weightsDir}/probes.json`;
let probeCount = 0;
try {
  const probes = JSON.parse(readFileSync(probesPath, "utf8"));
  for (const probe of probes.probes) {
    const got = scorer.score(dense(probe.bits));
    probeWorst = Math.max(probeWorst, Math.abs(got - probe.score));
    probeCount += 1;
  }
} catch (e) {
  if (e.code !== "ENOENT") throw e;
}

const out = {
  arm: "tab",
  fp_len: meta.fp_len,
  fp_radius: meta.fp_radius,
  use_chirality: meta.use_chirality,
  score_scale: meta.score_scale,
  weights_sha256: meta.weights_sha256,
  probes: { compared: probeCount, worst: probeWorst },
  cases,
};
writeFileSync(outPath, `${JSON.stringify(out, null, 1)}\n`);
console.log(
  JSON.stringify({ cases: cases.length, probes: probeCount, probe_worst: probeWorst })
);
