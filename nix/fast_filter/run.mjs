// The ported fast_filter, run over a corpus of reactions, recorded for
// comparison.
//
// usage: node run.mjs <chem dir> <module dir> <weights dir> <corpus> <out.json>
//
// Loads the same two things a browser would — the Emscripten chemistry module
// for fingerprints and the wasm-bindgen fast_filter module for the arithmetic
// — under node, because nothing here needs a DOM. The browser page is the next
// step and will share this file's shape.
//
// Three things are recorded per reaction and not one. The score is the answer;
// the two fingerprints are what the answer was computed from, so a difference
// is attributable; and the verdict at the threshold is what a search actually
// uses, which can agree when the scores differ and disagree when they barely
// do. `probes` (fingerprints whose scores come from TensorFlow itself, in the
// weights derivation) says whether the arithmetic is even in question.
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [chemDir, moduleDir, weightsDir, corpusPath, outPath, thresholdArg] =
  process.argv.slice(2);

// Upstream's own default, from `expand_one`'s `filter_threshold`.
const threshold = thresholdArg === undefined ? 0.75 : Number(thresholdArg);

const load = (path) => import(pathToFileURL(resolve(path)).href);

const { default: createChemModule } = await load(`${chemDir}/chem.mjs`);
const chem = await createChemModule();

const fastFilter = await load(`${moduleDir}/fast_filter/fast_filter.js`);
await fastFilter.default({
  module_or_path: readFileSync(resolve(moduleDir, "fast_filter/fast_filter_bg.wasm")),
});

const meta = JSON.parse(readFileSync(`${weightsDir}/meta.json`, "utf8"));
const filter = new fastFilter.Filter(
  readFileSync(`${weightsDir}/meta.json`, "utf8"),
  readFileSync(`${weightsDir}/weights.bin`)
);

// The fingerprint, as upstream computes it: width, radius and chirality from
// meta.json rather than restated here, so a re-converted model cannot end up
// scored through the wrong fingerprint. No canonicalisation first, because
// upstream's `mol_smi_to_morgan_fp` fingerprints whatever string it is given
// — the fingerprint is of the parsed graph either way, and matching the call
// is cheaper than arguing that the difference does not matter.
const bitsOf = (smiles) => {
  const bits = chem.morganBits(smiles, meta.fp_radius, meta.fp_len, meta.use_chirality);
  return bits ? Array.from(bits) : null;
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
for (const reaction of corpus) {
  const [reactants, , product] = reaction.split(">");
  if (product === undefined) throw new Error(`not a reaction: ${reaction}`);
  // Recorded even when null, because "neither side could read it" is an
  // answer about parsing and not about plausibility — and an unreadable
  // molecule here scores near 1.0 rather than 0.0, so it must be visible.
  const productBits = bitsOf(product);
  const reactantBits = bitsOf(reactants);
  const score = filter.scoreReaction(reaction, (part) => {
    const bits = bitsOf(part);
    return bits ? dense(bits) : null;
  });
  cases.push({
    reaction,
    score,
    // Upstream's test is `if plausibility < threshold: continue`, so a score
    // exactly equal to the threshold is KEPT. `>=`, not `>`.
    passes: score >= threshold,
    product_bits: productBits,
    reactant_bits: reactantBits,
  });
}

// The probes travel with the weights: scoring them here says whether this
// arm's arithmetic is the arithmetic the weights were checked against. Under
// wasm the accumulation order differs from the native crate's and from
// TensorFlow's Eigen, so this number is expected to be small and not zero,
// and recording it is the point. `inside` carries through because a probe set
// that saturated would agree for free.
let probeWorst = 0;
let probeCount = 0;
let probeInside = 0;
try {
  const probes = JSON.parse(readFileSync(`${weightsDir}/probes.json`, "utf8"));
  for (const probe of probes.probes) {
    const got = filter.score(dense(probe.pfp_bits), dense(probe.rfp_bits));
    probeWorst = Math.max(probeWorst, Math.abs(got - probe.score));
    probeCount += 1;
    if (probe.score > 1e-3 && probe.score < 1 - 1e-3) probeInside += 1;
  }
} catch (e) {
  if (e.code !== "ENOENT") throw e;
}

const out = {
  arm: "tab",
  fp_len: meta.fp_len,
  fp_radius: meta.fp_radius,
  use_chirality: meta.use_chirality,
  use_features: meta.use_features,
  threshold,
  weights_sha256: meta.weights_sha256,
  probes: { compared: probeCount, worst: probeWorst, inside: probeInside },
  cases,
};
writeFileSync(outPath, `${JSON.stringify(out, null, 1)}\n`);
console.log(
  JSON.stringify({
    cases: cases.length,
    passes: cases.filter((c) => c.passes).length,
    probes: probeCount,
    probes_inside: probeInside,
    probe_worst: probeWorst,
  })
);
