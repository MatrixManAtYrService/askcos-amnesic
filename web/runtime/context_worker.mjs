// The condition recommender, in a worker of its own.
//
// The first module ported under the rule PLAN.md's phase 8 sets: a worker a
// module, so that ending the worker gives back the memory it took. A WASM
// memory grows and never shrinks, and this model is 155 MB of it.
//
// It holds the model and nothing else. A reaction's fingerprints are made
// by the runtime's worker, which has the chemistry already; a second RDKit
// here would cost more than the model does. Nothing is kept that the page
// cannot make again: the weights are in the browser's store once fetched,
// so starting this again reads a disk and asks no host.
//
//     call("boot", { base, sources, manifest, folder })  ->  { params, sha256, memory, timings, data }
//     call("uncleaned", product, reactants, n, withSmiles, returnScores)  ->  JSON text
//     call("cleaned", product, reactants, n)                              ->  JSON text
//     call("combos", product, reactants)                                  ->  JSON text
//
// `product` and `reactants` are fingerprints' on bits, as `Uint32Array`s.
import { serve } from "../../amnesic/rpc.mjs";
import { loadRecommender } from "./context.mjs";
import { openData } from "./open.mjs";

let held = null;
const need = () => {
  if (!held) throw new Error("the condition recommender has not been booted");
  return held.recommender;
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
    // The module's code is the page's; its weights are data, by hash.
    held = await loadRecommender({
      module: (_kind, rel) => import(new URL(`module/${rel}`, base).href),
      bytes: (kind, rel) =>
        kind === "context"
          ? timed("weights", () => data.bytes(`context/${rel}`))
          : fetched(`module/${rel}`).then(async (response) => new Uint8Array(await response.arrayBuffer())),
      text: (_kind, rel) => data.text(`context/${rel}`),
    });
    return { params: held.params, sha256: held.sha256, memory: held.memory, timings, data: data.report() };
  },
  uncleaned: (product, reactants, n, withSmiles, returnScores) => need().uncleaned(product, reactants, n, withSmiles, returnScores),
  cleaned: (product, reactants, n) => need().cleaned(product, reactants, n),
  combos: (product, reactants) => need().combos(product, reactants),
});
