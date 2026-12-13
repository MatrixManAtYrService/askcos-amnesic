// Ask the port's gateway what a file of steps says, and keep each answer.
//
// usage: node ask.mjs <dirs.json> <catalogue.parquet> <steps.jsonl> <out.jsonl> [model]
//
// The other half asks upstream's gateway the same steps over HTTP
// (`verify/askcos_verify/routes.py`). A step is one of:
//
//   { name, method, url, body }     dispatched as the frontend's `fetch` would be
//   { name, standardize: <file> }   upstream's own unstandardised tree-search
//                                   result, put through this build's
//                                   `standardize` with this build's weights
//
// One line out per step: `{ name, status, type, body }`. A search asked for
// through `/api/tree-search/controller/call-async` is waited for before the
// next step, since upstream's half asks synchronously.
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

import { loadRuntime, nodeIo } from "./load.mjs";

const [dirsPath, cataloguePath, stepsPath, outPath, modelArg] = process.argv.slice(2);
if (!dirsPath || !cataloguePath || !stepsPath || !outPath) {
  console.error("usage: node ask.mjs <dirs.json> <catalogue.parquet> <steps.jsonl> <out.jsonl> [model]");
  process.exit(2);
}
const model = modelArg || "bkms_metabolic";
const dirs = { ...JSON.parse(readFileSync(resolve(dirsPath), "utf8")), cataloguePath };
const at = (rel) => import(pathToFileURL(resolve(`${dirs.runtimeDir}/${rel}`)).href);
const { makeJobs } = await at("amnesic/jobs.mjs");
const { makeStore } = await at("amnesic/state.mjs");
const { makeGateway } = await at("web/runtime/gateway.mjs");
const { standardize } = await at("web/runtime/frontend.mjs");
const { loadRecommender, makeConditions } = await at("web/runtime/context.mjs");
const { loadPredictor, makeForward, NAME: FORWARD } = await at("web/runtime/forward.mjs");
const { loadMapper, makeMapper, NAME: MAPPER } = await at("web/runtime/mapper.mjs");

const runtime = await loadRuntime(dirs, { model });
console.error(`ask: loaded ${JSON.stringify(runtime.versions)}`);
const jobs = makeJobs();
// The condition recommender, in the process where a page has it in a worker
// of its own: loaded when a step first asks it.
let recommender = null;
const conditions = makeConditions({
  async model({ load = true } = {}) {
    if (!load) return null;
    const held = await (recommender ??= loadRecommender(nodeIo(dirs)));
    return {
      params: held.params,
      uncleaned: (...args) => held.recommender.uncleaned(...args),
      cleaned: (...args) => held.recommender.cleaned(...args),
    };
  },
  bitsOf: async (smiles, params) => runtime.gateway.reactionBits(smiles, params),
});
// The forward predictor, likewise.
let predictor = null;
const forward = makeForward({
  async predictor({ load = true } = {}) {
    if (!load) return null;
    const held = await (predictor ??= loadPredictor(nodeIo(dirs)));
    return { predict: async (...args) => held.predict(...args) };
  },
  weigh: async (smiles) => runtime.gateway.chemistry("exactMolWt", smiles),
});
// The atom mapper, likewise.
let mapping = null;
const mapper = makeMapper({
  async mapper({ load = true } = {}) {
    if (!load) return null;
    return mapping ??= loadMapper(nodeIo(dirs));
  },
});
const gateway = makeGateway({
  runtime: {
    search: (...args) => runtime.search(...args),
    replay: (planner, text) => runtime.planners[planner].replay(text),
    expand: (...args) => runtime.expand(...args),
    replayExpansion: (text) => runtime.modules.expand_one.expandRecorded(text),
    scscores: (list) => runtime.gateway.scscores(list),
    priced: (list) => runtime.gateway.priced(list),
    chemistry: (op, ...args) => runtime.gateway.chemistry(op, ...args),
    sources: () => runtime.gateway.sources(),
    precedents: (...args) => runtime.gateway.precedents(...args),
    plausibility: async (...args) => runtime.plausibility(...args),
  },
  store: makeStore({ build: { versions: runtime.versions }, datasets: runtime.datasets }),
  jobs,
  // Every set this runtime holds, the one asked for first: upstream's stack
  // lists every set it was started with, whichever a request names.
  models: [model, ...Object.keys(dirs.modelDirs).filter((name) => name !== model).sort()],
  conditions,
  forward,
  mapper,
  here: [FORWARD, MAPPER],
});

const steps = readFileSync(resolve(stepsPath), "utf8")
  .split("\n")
  .filter((line) => line.trim() !== "")
  .map((line) => JSON.parse(line));
const out = [];
let filed = null;
for (const step of steps) {
  let answer;
  try {
    if (step.standardize) {
      const result = JSON.parse(readFileSync(resolve(step.standardize), "utf8"));
      const weights = {};
      for (const [smiles, node] of Object.entries(result.uds.node_dict)) {
        if (node.type === "chemical") weights[smiles] = await runtime.gateway.chemistry("exactMolWt", smiles);
      }
      answer = { status: 200, body: standardize(result, (smiles) => weights[smiles]) };
    } else {
      // `$result` is the id of the result filed last: upstream's half chose
      // its own, and this half's is made by the controller.
      const url = step.url.replace("$result", filed ?? "none-filed");
      answer = await gateway.dispatch({ method: step.method ?? "GET", url, body: step.body });
      await jobs.idle();
      if (step.url.startsWith("/api/tree-search/controller/call-async") && answer.status === 200) {
        const listed = await gateway.dispatch({ url: "/api/results/list" });
        filed = listed.body[0]?.result_id ?? filed;
      }
    }
  } catch (error) {
    answer = { status: 0, body: { thrown: String(error?.message ?? error) } };
  }
  out.push(JSON.stringify({ name: step.name, status: answer.status, type: answer.type ?? "application/json", body: answer.body }));
  console.error(`ask: ${step.name} -> ${answer.status}`);
}
writeFileSync(resolve(outPath), out.join("\n") + "\n");
runtime.close();
