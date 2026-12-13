// The atom mapper, in a worker of its own.
//
// The third module ported under the rule PLAN.md's phase 8 sets: a worker a
// module, so that ending the worker gives back the memory it took. Like the
// forward predictor's it is chemistry at both ends, so it holds an RDKit of
// its own (`nix/chem/mapper.cpp`) beside the tokenizer and the mapping
// (`modules/atom_map_rxnmapper`); unlike it, its network is a converted
// graph, so it holds an ONNX Runtime session of its own as well. A request
// is answered here from end to end: nothing is asked of the runtime's
// worker. The graph is in the browser's store once fetched, so starting
// this again reads a disk and asks no host.
//
//     call("boot", { base, sources, manifest, folder })  ->  { rdkit, ort, sha256, memory, timings, data }
//     call("map", reactions)                             ->  [{ mapped_rxn, confidence } | null]
//     call("reactingAtoms", target, outcomes)            ->  [{ mapped_smiles, reacting_atoms }]
//     call("stages", reactions)                          ->  every stage, for a comparison to read
import { serve } from "../../amnesic/rpc.mjs";
import { loadMapper } from "./mapper.mjs";
import { openData } from "./open.mjs";

let held = null;
const need = () => {
  if (!held) throw new Error("the atom mapper has not been booted");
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
    // The module's code, its chemistry and ONNX Runtime are the page's; its
    // graph and vocabulary are data, by hash.
    const places = { module: "module", mapperChem: "mapper-chem", ort: "ort" };
    held = await timed("all", () => loadMapper({
      module: (kind, rel) => import(new URL(`${places[kind]}/${rel}`, base).href),
      bytes: (kind, rel) =>
        kind === "mapper"
          ? timed("graph", () => data.bytes(`mapper/${rel}`))
          : fetched(`module/${rel}`).then(async (response) => new Uint8Array(await response.arrayBuffer())),
      text: (_kind, rel) => data.text(`mapper/${rel}`),
      ortWasmPaths: new URL("ort/", base).href,
    }));
    return { rdkit: held.rdkit, ort: held.ort, sha256: held.sha256, memory: held.memory, timings, data: data.report() };
  },
  map: (reactions) => need().map(reactions),
  reactingAtoms: (target, outcomes) => need().reactingAtoms(target, outcomes),
  stages: (reactions) => need().stages(reactions),
});
