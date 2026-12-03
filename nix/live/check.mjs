// Build-time check of the live expansion.
//
// usage: node check.mjs <dirs.json> <catalogue.parquet>
//
// What it holds the runtime to, none of which needs upstream:
//
// - the loop ends, and ends in an expansion, for molecules that have one;
// - the recording it filled replays, through the same crate with no service
//   behind it, to the same text — so a saved recording is a complete answer;
// - a molecule the chemistry cannot read is refused, not expanded to nothing;
// - a template set that is not loaded is an error that says so, where
//   upstream would quietly narrow the answer;
// - a miss whose key needs escaping survives the trip out of the crate.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

import { loadRuntime } from "./load.mjs";

const [dirsPath, cataloguePath] = process.argv.slice(2);
const dirs = { ...JSON.parse(readFileSync(resolve(dirsPath), "utf8")), cataloguePath };
const load = (path) => import(pathToFileURL(resolve(path)).href);
const { parseMissing } = await load(`${dirs.runtimeDir}/web/runtime/expand.mjs`);
const { replayToFixpoint, Stalled } = await load(`${dirs.runtimeDir}/amnesic/replay.mjs`);

const failures = [];
const check = (what, ok, detail = "") => {
  console.log(`${ok ? "ok  " : "FAIL"} ${what}${detail ? `: ${detail}` : ""}`);
  if (!ok) failures.push(what);
};

// -- the loop, with no chemistry in it ------------------------------------------
{
  const world = { a: 1, b: 2, c: 3 };
  const run = (recording) => {
    const missing = Object.keys(world).filter((k) => !(k in recording)).slice(0, 1);
    return missing.length ? { done: false, missing } : { done: true, value: { ...recording } };
  };
  const filled = await replayToFixpoint({
    recording: {},
    run,
    fill: async (recording, missing) => missing.forEach((k) => (recording[k] = world[k])),
  });
  check("the loop fills one answer a round and stops", filled.rounds === 3 && filled.value.c === 3);
  let stalled = false;
  try {
    await replayToFixpoint({ recording: {}, run, fill: async () => {} });
  } catch (error) {
    stalled = error instanceof Stalled;
  }
  check("a fill that answers nothing is a stall, not a spin", stalled);
}

// A SMILES with a backslash, as the crate's `{:?}` spells it.
const odd = parseMissing(String.raw`canonicalize("F/C=C\\F")`);
check("a key with a backslash is read back whole", odd.what === "canonicalize" && odd.key === "F/C=C\\F");

// -- the runtime ------------------------------------------------------------------
const model = "bkms_metabolic";
const runtime = await loadRuntime(dirs, { model });
const options = {
  backends: [
    { retro_backend: "template_relevance", retro_model_name: model, max_num_templates: 100, max_cum_prob: 0.995 },
  ],
  use_fast_filter: true,
  filter_threshold: 0.75,
  rerank: "relevance_heuristic",
};

const moduleDir = dirs.moduleDir;
const expandOne = await load(`${moduleDir}/expand_one/expand_one.js`);
await expandOne.default({
  module_or_path: readFileSync(resolve(moduleDir, "expand_one/expand_one_bg.wasm")),
});

for (const smiles of ["CC(=O)Oc1ccccc1C(=O)O", "OC(=O)CCC(=O)O", "C[C@H](N)C(=O)O"]) {
  const expanded = await runtime.expand(smiles, options);
  const outcomes = expanded.answer.expansion?.outcomes ?? [];
  check(
    `${smiles} expands`,
    expanded.answer.outcome === "expanded" && outcomes.length > 0,
    `${outcomes.length} outcome(s) in ${expanded.rounds} round(s)`
  );
  const ranks = outcomes.map((o) => o.precursor_rank);
  check(`${smiles}: ranks run 1..n`, ranks.every((rank, i) => rank === i + 1));
  const replayed = expandOne.expandRecorded(JSON.stringify(expanded.request));
  check(`${smiles}: its recording replays to the same text`, replayed === expanded.text);
}

const unreadable = await runtime.expand("C(C", options);
check("an unreadable molecule is refused", unreadable.answer.outcome === "refused", unreadable.answer.why);

let said = "";
try {
  await runtime.expand("CCO", {
    ...options,
    backends: [{ ...options.backends[0], retro_model_name: "reaxys" }],
  });
} catch (error) {
  said = String(error.message);
}
check("a template set that is not loaded is named", said.includes("reaxys") && said.includes(model), said);

runtime.close();
if (failures.length) {
  console.error(`live: ${failures.length} check(s) failed`);
  process.exit(1);
}
console.log("live: all checks passed");
