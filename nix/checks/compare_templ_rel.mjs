// Compare the candidate template relevance module against a recording of
// upstream's answers.
//
// usage: node compare_templ_rel.mjs <chem dir> <module dir> <onnx dir>
//                                   <golden.json> <logits.json>
//
// The candidate is: WASM RDKit + rdchiral_cpp for chemistry, the Rust
// template_relevance module for ranking and bookkeeping, and logits from the
// ONNX graph converted from upstream's checkpoint.
//
// Three comparisons, in order, because each only means something if the one
// before it held:
//
// 1. Provenance. The logits file must have been computed from this module's
//    own fingerprints: its canonical SMILES and bits have to be the ones this
//    chem module produces now. A difference means a stale logits file or a
//    chem module other than the one the logits were built from, and nothing
//    later would mean anything. Always a failure.
//
// 2. The candidate's model input against upstream's. The recording carries
//    the canonical SMILES and fingerprint bits from inside upstream's own
//    environment, at its pinned RDKit.
//
//    When the candidate's RDKit *is* upstream's, this is the strongest check
//    here and a difference is always a failure: the same RDKit version, native
//    and under Emscripten, must produce the same fingerprint, so a difference
//    is a broken WASM build. (This replaces comparing WASM against whatever
//    RDKit nixpkgs happens to carry, which only ever tested the versions
//    against each other.)
//
//    When the versions differ, a chirality-aware Morgan fingerprint is not
//    stable across them, so for some molecules the two networks are fed
//    different vectors. Where that happens, ranking and scores are *not
//    comparable*: they are downstream of the input. Those molecules are
//    counted and reported, and only the chemistry is compared for them
//    (below). That is a cost of the RDKit version choice, not a bug in the
//    port; see PLAN.md.
//
// 3. The output. Where the inputs agree: the sequence of template ids best
//    first, the precursors each template produced, and each template's score.
//    Where the inputs differ: for every template both sides applied, that the
//    candidate's chemistry can produce each precursor upstream attributed to
//    it. Per-template sets cannot be compared directly there, because both
//    sides credit a precursor to the first template, by rank, that produced
//    it — so a different ranking moves precursors between templates even when
//    the chemistry is identical. Applying the template afresh sidesteps the
//    attribution entirely.
//
// Order *within* one template's outcomes is never compared: it comes from
// rdchiral's internal iteration, and the two sides run different rdchiral
// implementations. Both sides' SMILES are canonicalised with the candidate's
// RDKit first, so a difference in how a newer RDKit writes the same molecule
// does not read as a chemistry difference.
//
// Upstream precursors the candidate's RDKit refuses to parse are set aside,
// not counted as mismatches: upstream's pinned RDKit accepts valences later
// versions reject, such as the hypervalent phosphorus BKMS phosphate
// templates produce (`CCO[PH](=O)(=O)O`). Where every precursor of a template
// is of that kind, the candidate drops the template, so that template is set
// aside too. Both counts are printed.

import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [chemDir, moduleDir, onnxDir, goldenPath, logitsPath] = process.argv.slice(2);

// Covers the ONNX conversion's measured logit difference carried through softmax.
const SCORE_TOLERANCE = 1e-4;

// The handler's own default, which a direct call that omits the field gets,
// and which this comparator asks the candidate for by passing "{}".
const MAX_CUM_PROB = 0.999;

// Truncation by cumulative probability is a knife edge: the candidate's scores
// come from the converted ONNX graph and upstream's from PyTorch, so a sum
// that reaches MAX_CUM_PROB within this much is decided by the conversion's
// rounding rather than by the port. A template included on one side and not
// the other, at a rank where the cumulative probability is this close to the
// threshold, is set aside and counted. Measured difference for one such case:
// 5.3e-8.
const BOUNDARY_TOLERANCE = 1e-6;

const load = async (path) => import(pathToFileURL(resolve(path)).href);

const { default: createChemModule } = await load(`${chemDir}/chem.mjs`);
const chem = await createChemModule();

const templRel = await load(`${moduleDir}/template_relevance/template_relevance.js`);
// Built for the web, so it fetches its .wasm by URL; under node, pass bytes.
await templRel.default({
  module_or_path: readFileSync(
    resolve(moduleDir, "template_relevance/template_relevance_bg.wasm")
  ),
});

const templatesJsonl = readFileSync(`${onnxDir}/templates.jsonl`, "utf8");
const set = new templRel.TemplateSet(templatesJsonl);

// Template id -> the SMARTS to apply, in the handler's pseudo-molecule form.
const smartsById = new Map();
for (const line of templatesJsonl.split("\n")) {
  if (!line.trim()) continue;
  const template = JSON.parse(line);
  smartsById.set(
    template._id,
    `(${template.reaction_smarts.replace(">>", ")>>(")})`
  );
}
const golden = JSON.parse(readFileSync(goldenPath, "utf8"));
const logits = JSON.parse(readFileSync(logitsPath, "utf8"));
const meta = logits.meta;

const upstreamInputs = golden.upstream_inputs;
if (!upstreamInputs) {
  console.log(
    `${goldenPath} has no upstream_inputs; re-record it with 'nix run .#golden-templ-rel'`
  );
  process.exit(1);
}
if (
  upstreamInputs.radius !== meta.radius ||
  upstreamInputs.fp_size !== meta.fp_size
) {
  console.log(
    `fingerprint parameters disagree: recording says radius ${upstreamInputs.radius} ` +
      `size ${upstreamInputs.fp_size}, the checkpoint says ${meta.radius} / ${meta.fp_size}`
  );
  process.exit(1);
}

// Whether the candidate's chemistry is upstream's own RDKit release. It
// decides how much of the output is comparable at all, so say it out loud.
const sameRdkit = chem.rdkitVersion() === upstreamInputs.rdkit_version;

if (logits.rdkit_version !== chem.rdkitVersion()) {
  console.log(
    `the logits were computed from RDKit ${logits.rdkit_version} fingerprints ` +
      `but this chem module is ${chem.rdkitVersion()}; rebuild the logits`
  );
  process.exit(1);
}

console.log(
  `candidate: RDKit ${chem.rdkitVersion()}, ${set.length} templates\n` +
    `golden:    ${golden.service} ${golden.model}, ${golden.cases.length} molecules, ` +
    `inputs from RDKit ${upstreamInputs.rdkit_version}\n` +
    `score tolerance ${SCORE_TOLERANCE}` +
    (sameRdkit
      ? "\nsame RDKit on both sides: a fingerprint difference is a failure, not an artefact"
      : "")
);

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

// Canonical form of a precursor set, or null when this RDKit rejects a part.
const canon = (smiles) => {
  const parts = smiles.split(".").map((part) => chem.canonSmiles(part, true));
  return parts.some((part) => part === "") ? null : parts.sort().join(".");
};

// Group a response's rows by template rank: rank -> {id, score, precursors}.
const group = (response) => {
  const groups = new Map();
  response.templates.forEach((template, i) => {
    const rank = template.template_rank;
    if (!groups.has(rank)) {
      groups.set(rank, {
        id: template._id,
        rank,
        score: response.scores[i],
        precursors: new Set(),
      });
    }
    groups.get(rank).precursors.add(response.reactants[i]);
  });
  return groups;
};

const sameList = (a, b) => a.length === b.length && a.every((x, i) => x === b[i]);

// Cumulative probability of the top `rank` templates, in double precision.
// Both sides rank over every template, so a template's `template_rank` is its
// position in that ranking whether or not it produced anything.
const cumulativeProbability = (logitValues) => {
  const max = Math.max(...logitValues);
  const exps = logitValues.map((x) => Math.exp(x - max));
  const total = exps.reduce((a, b) => a + b, 0);
  const sorted = exps.map((e) => e / total).sort((a, b) => b - a);
  const prefix = new Float64Array(sorted.length + 1);
  for (let i = 0; i < sorted.length; i += 1) prefix[i + 1] = prefix[i] + sorted[i];
  return (rank) => prefix[Math.min(rank, sorted.length)];
};
const sameSet = (a, b) => a.size === b.size && [...a].every((x) => b.has(x));
const only = (a, b) => [...a].filter((x) => !b.has(x));

let mismatched = 0;
let inputDiverged = 0;
let unparsedTotal = 0;
let unrepresentableTotal = 0;
let boundaryTotal = 0;
const byLogits = new Map(logits.cases.map((c) => [c.smiles, c]));

for (const { smiles, response: want } of golden.cases) {
  const problems = [];
  const scored = byLogits.get(smiles);
  const upstream = upstreamInputs.cases[smiles];
  if (!scored || !upstream) {
    console.log(`SKIP ${smiles}: not in the ${scored ? "recording" : "logits"}`);
    continue;
  }

  // 1. Provenance: the logits belong to this module's own fingerprint.
  const canonical = chem.canonSmiles(smiles, true);
  const bits = chem.morganBits(canonical, meta.radius, meta.fp_size, meta.use_chirality);
  if (canonical !== scored.canonical || !sameList(bits ?? [], scored.bits)) {
    problems.push(
      `the logits were computed from a different input: ${scored.canonical} / ` +
        `${scored.bits.length} bits, this module says ${canonical} / ` +
        `${(bits ?? []).length} bits`
    );
  }

  // 2. The candidate's model input against upstream's.
  const inputDiffers =
    canonical !== upstream.canonical || !sameList(bits ?? [], upstream.bits);
  let inputNote = "";
  if (inputDiffers) {
    inputDiverged += 1;
    if (sameRdkit) {
      problems.push(
        `the model input differs from upstream's at the same RDKit ` +
          `${upstreamInputs.rdkit_version}, so the WASM build is at fault`
      );
    }
    if (canonical !== upstream.canonical) {
      inputNote =
        `canonical SMILES differs from RDKit ${upstreamInputs.rdkit_version}: ` +
        `${canonical} vs ${upstream.canonical}`;
    } else {
      const ours = new Set(bits ?? []);
      const theirs = new Set(upstream.bits);
      inputNote =
        `fingerprint differs from RDKit ${upstreamInputs.rdkit_version}: ` +
        `${only(ours, theirs).length} bits ours only, ${only(theirs, ours).length} theirs only`;
    }
  }

  const candidate = JSON.parse(
    set.predict(canonical, Float32Array.from(scored.logits), "{}", apply)
  );

  // Set aside upstream templates whose every precursor this RDKit rejects.
  let unparsed = 0;
  let unrepresentable = 0;
  const canonGroup = (precursors) => {
    const out = new Set();
    for (const precursor of precursors) {
      const c = canon(precursor);
      if (c === null) unparsed += 1;
      else out.add(c);
    }
    return out;
  };

  const gotGroups = group(candidate);
  const wantGroups = group(want);
  const gotRanks = [...gotGroups.keys()].sort((a, b) => a - b);
  const wantRanks = [...wantGroups.keys()]
    .sort((a, b) => a - b)
    .filter((rank) => {
      const precursors = [...wantGroups.get(rank).precursors];
      const allRejected = precursors.every((p) => canon(p) === null);
      if (allRejected) {
        unparsed += precursors.length;
        unrepresentable += 1;
      }
      return !allRejected;
    });

  let boundary = 0;
  if (!inputDiffers) {
    // 3a. Inputs agree, so the whole output must agree, except at the
    // truncation boundary.
    const cumulative = cumulativeProbability(scored.logits);
    const atBoundary = (rank) =>
      Math.abs(cumulative(rank) - MAX_CUM_PROB) <= BOUNDARY_TOLERANCE;

    // Trim trailing templates whose inclusion the threshold decides.
    const trim = (ranks, groups, otherLength) => {
      const kept = [...ranks];
      while (kept.length > otherLength && atBoundary(kept[kept.length - 1])) {
        boundary += 1;
        kept.pop();
      }
      return kept;
    };
    const gotKept = trim(gotRanks, gotGroups, wantRanks.length);
    const wantKept = trim(wantRanks, wantGroups, gotKept.length);

    const gotIds = gotKept.map((r) => gotGroups.get(r).id);
    const wantIds = wantKept.map((r) => wantGroups.get(r).id);
    const firstIdDiff = wantIds.findIndex((id, i) => id !== gotIds[i]);
    if (gotIds.length !== wantIds.length || firstIdDiff !== -1) {
      problems.push(
        `templates applied: ${gotIds.length} vs ${wantIds.length}` +
          (firstIdDiff !== -1 ? `, first difference at position ${firstIdDiff + 1}` : "")
      );
    } else {
      for (const [i, rank] of wantKept.entries()) {
        const g = gotGroups.get(gotKept[i]);
        const w = wantGroups.get(rank);
        const gotPrecursors = canonGroup(g.precursors);
        const wantPrecursors = canonGroup(w.precursors);
        if (!sameSet(gotPrecursors, wantPrecursors)) {
          const extra = only(gotPrecursors, wantPrecursors);
          const missing = only(wantPrecursors, gotPrecursors);
          problems.push(
            `template ${w.id} (rank ${rank}): ${missing.length} missing, ${extra.length} extra` +
              (missing.length ? `\n    missing: ${missing[0]}` : "") +
              (extra.length ? `\n    extra:   ${extra[0]}` : "")
          );
        }
        if (Math.abs(g.score - w.score) > SCORE_TOLERANCE) {
          problems.push(`template ${w.id} (rank ${rank}): score ${g.score} vs ${w.score}`);
        }
      }
    }
  } else {
    // 3b. Inputs differ, so test only the chemistry: can the candidate
    // produce what upstream attributed to each template both sides applied?
    const gotIds = new Set(gotRanks.map((r) => gotGroups.get(r).id));
    const shared = wantRanks
      .map((r) => wantGroups.get(r))
      .filter((group) => gotIds.has(group.id));
    let unreachable = 0;
    let firstProblem = "";
    for (const group of shared) {
      const smarts = smartsById.get(group.id);
      if (!smarts) {
        problems.push(`template ${group.id} is not in templates.jsonl`);
        continue;
      }
      const reachable = new Set(
        apply(smarts, canonical).map(canon).filter((c) => c !== null)
      );
      for (const precursor of canonGroup(group.precursors)) {
        if (!reachable.has(precursor)) {
          unreachable += 1;
          if (!firstProblem) {
            firstProblem =
              `template ${group.id} (upstream rank ${group.rank ?? "?"}): the candidate's ` +
              `chemistry cannot produce ${precursor}`;
          }
        }
      }
    }
    if (unreachable) {
      problems.push(
        `${unreachable} precursors upstream attributed to shared templates are ` +
          `not reachable\n    ${firstProblem}`
      );
    }
    inputNote +=
      `; ranking not comparable, chemistry of ${shared.length} shared templates checked`;
  }

  unparsedTotal += unparsed;
  unrepresentableTotal += unrepresentable;
  boundaryTotal += boundary;
  const boundaryNote = boundary
    ? `${boundary} template${boundary > 1 ? "s" : ""} at the cumulative-probability cut`
    : "";
  const asideNote = unparsed
    ? `  (set aside: ${unparsed} unparseable precursors` +
      (unrepresentable ? `, ${unrepresentable} templates with no parseable outcome` : "") +
      (boundaryNote ? `, ${boundaryNote}` : "") +
      ")"
    : boundaryNote
      ? `  (set aside: ${boundaryNote})`
      : "";

  if (problems.length) {
    mismatched += 1;
    console.log(`FAIL ${smiles}${asideNote}`);
    if (inputNote) console.log(`  input: ${inputNote}`);
    for (const problem of problems) console.log(`  ${problem}`);
  } else if (inputDiffers) {
    console.log(`ok*  ${smiles}  ${candidate.reactants.length} precursors${asideNote}`);
    console.log(`  input: ${inputNote}`);
  } else {
    console.log(`ok   ${smiles}  ${candidate.reactants.length} precursors${asideNote}`);
  }
}

console.log(
  sameRdkit
    ? `\nthe candidate runs upstream's own RDKit ${chem.rdkitVersion()}, so the only ` +
      `allowance left is float rounding:\n` +
      `  ${unparsedTotal} upstream precursors this RDKit rejects, of which ` +
      `${unrepresentableTotal} accounted for every outcome of their template\n` +
      `  ${inputDiverged}/${golden.cases.length} molecules fingerprint differently ` +
      `(a failure at the same version, not an artefact)\n` +
      `  ${boundaryTotal} templates set aside at the cumulative-probability cut, ` +
      `where the ONNX conversion's rounding decides inclusion`
    : `\nversion artefacts, RDKit ${upstreamInputs.rdkit_version} (upstream) vs ` +
      `${chem.rdkitVersion()} (candidate):\n` +
      `  ${unparsedTotal} upstream precursors this RDKit rejects, of which ` +
      `${unrepresentableTotal} accounted for every outcome of their template\n` +
      `  ${inputDiverged}/${golden.cases.length} molecules fingerprint differently, ` +
      `marked ok* above: the model saw a different vector, so ranking was not compared\n` +
      `  ${boundaryTotal} templates set aside at the cumulative-probability cut, ` +
      `where the ONNX conversion's rounding decides inclusion`
);
console.log(
  mismatched
    ? `${mismatched}/${golden.cases.length} molecules differ`
    : `all ${golden.cases.length} molecules match`
);
process.exit(mismatched);
