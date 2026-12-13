// The forward predictor, in a worker of its own.
//
// The second module ported under the rule PLAN.md's phase 8 sets: a worker
// a module, so that ending the worker gives back the memory it took. Unlike
// the condition recommender's, this one is chemistry throughout, so it
// holds an RDKit of its own (`nix/chem/forward.cpp`) beside the networks
// (`modules/forward_wldn5`), and a request is answered here from end to
// end: nothing is asked of the runtime's worker. The weights are in the
// browser's store once fetched, so starting this again reads a disk and
// asks no host.
//
//     call("boot", { base, sources, manifest, folder })  ->  { models, rdkit, sha256, memory, timings, data }
//     call("predict", model, reactants)                  ->  the service's results: [[{ rank, outcome, score, prob, mol_wt }]]
//     call("stages", model, reactants)                   ->  { graph, picked, written }, for a comparison to read
import { serve } from "../../amnesic/rpc.mjs";
import { loadPredictor } from "./forward.mjs";
import { openData } from "./open.mjs";

let held = null;
const need = () => {
  if (!held) throw new Error("the forward predictor has not been booted");
  return held;
};

serve(self, {
  async boot({ base, sources = [], manifest = null, folder = null }) {
    const data = await openData(base, sources, manifest, folder);
    const timings = {};
    const timed = async (name, body) => {
      const started = performance.now();
      const value = await body();
      timings[name] = Math.round(performance.now() - started);
      return value;
    };
    const fetched = async (rel) => {
      const address = new URL(rel, base).href;
      const response = await fetch(address);
      if (!response.ok) throw new Error(`${address}: ${response.status}`);
      return response;
    };
    // The module's code and its chemistry are the page's; its weights are
    // data, by hash.
    held = await loadPredictor({
      module: (kind, rel) => import(new URL(`${kind === "forwardChem" ? "forward-chem" : "module"}/${rel}`, base).href),
      bytes: (kind, rel) =>
        kind === "forward"
          ? timed("weights", () => data.bytes(`forward/${rel}`))
          : fetched(`module/${rel}`).then(async (response) => new Uint8Array(await response.arrayBuffer())),
      text: (_kind, rel) => data.text(`forward/${rel}`),
    });
    return { models: held.models, rdkit: held.rdkit, sha256: held.sha256, memory: held.memory, timings, data: data.report() };
  },
  predict: (model, reactants) => need().predict(model, reactants),
  stages: (model, reactants) => {
    const { graph, picked, written } = need().stages(model, reactants);
    return { graph, picked, written };
  },
});
