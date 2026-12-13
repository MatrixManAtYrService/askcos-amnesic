// Atom mapping: upstream's `atom_map/rxnmapper`, which is IBM's RXNMapper,
// what `expand_one` does with its answer, and the gateway's routes that
// reach it.
//
// A reaction goes through four things (`modules/atom_map_rxnmapper`'s
// header has them at length):
//
//   nix/chem/mapper.cpp            the compounds canonicalised and sorted
//   modules/atom_map_rxnmapper     the tokenizer
//   an ONNX graph                  one attention head of an ALBERT
//   modules/atom_map_rxnmapper     the mapping, from that attention
//   nix/chem/mapper.cpp            the reaction written again, mapped
//
// and `expand_one` then asks which of the target's atoms changed
// (`mapper.cpp`'s `reacting`). This file is what stands between those and a
// request: the service's one call, the two wrappers upstream's gateway puts
// in front of it, their routes
//
//   POST /api/atom-map/controller/call-sync | call-async   wrappers/atom_map/controller.py
//   POST /api/atom-map/call-sync            | call-async   the same wrapper's other prefix
//   POST /api/atom-map/rxnmapper/call-sync  | call-async   wrappers/atom_map/rxnmapper.py
//
// and `reactingAtoms`, which is the block of `expand_one_controller.py`
// that runs when a one-step expansion is asked with `return_reacting_atoms`,
// as upstream's frontend asks every one. The controller's other two
// backends (`indigo`, `wln`) are not in this build, and are refused by name.
//
// Environment-neutral: no `fs`, no DOM, no worker. Whoever holds the mapper
// hands it in. In a page that is a worker of its own (`mapper_worker.mjs`),
// started when a request first needs it; under node it is in the process.
import { Refused } from "../../amnesic/dispatch.mjs";
import { sha256 } from "../../amnesic/digest.mjs";

// Upstream's name for the module, which is the dataset's name in a manifest
// and what a profile names to have it.
export const NAME = "atom_map_rxnmapper";
export const DESCRIPTION = "Atom mapper based on IBM RXNMapper";

// How many reactions the network is asked at once, and how many tokens a
// batch may hold with its padding. Upstream's service asks 256 at once (32
// when any is past 300 characters); a tab has one thread and its user is
// waiting, so the batches are small and of like lengths. A reaction's
// answer does not depend on what it is batched with beyond rounding
// (`nix/weights/convert_rxnmapper.py` measures it).
const BATCH = 16;
const BATCH_TOKENS = 2048;

// The mapper, from an `io` (`assemble.mjs`'s shape: `module`, `text`,
// `bytes`, `ortWasmPaths`): `{ map, stages, reactingAtoms, sha256, memory, rdkit }`.
export async function loadMapper(io) {
  const made = await io.module("module", `${NAME}/${NAME}.js`);
  const wasm = await made.default({ module_or_path: await io.bytes("module", `${NAME}/${NAME}_bg.wasm`) });
  const chem = await (await io.module("mapperChem", "chem.mjs")).default();
  const metaText = await io.text("mapper", "meta.json");
  const meta = JSON.parse(metaText);
  const mapper = new made.Mapper(metaText);

  const graph = await io.bytes("mapper", "model.onnx");
  const graphDigest = await sha256(graph);
  if (graphDigest !== meta.graph_sha256) {
    throw new Error(`${NAME}: model.onnx is ${graphDigest}, and its meta.json names ${meta.graph_sha256}`);
  }
  const ort = await io.module("ort", "ort.wasm.min.mjs");
  ort.env.wasm.numThreads = 1; // no SharedArrayBuffer, so no isolation headers needed
  ort.env.wasm.wasmPaths = io.ortWasmPaths;
  ort.env.logLevel = "warning";
  // Every execution provider is named: ONNX Runtime Web falls back silently
  // otherwise, and what answered would not be known.
  const session = await ort.InferenceSession.create(graph, { executionProviders: ["wasm"], graphOptimizationLevel: "all" });

  // The head's attention for each row of ids, each cut to its own length.
  async function attend(rows) {
    const longest = Math.max(...rows.map((row) => row.length));
    const ids = new BigInt64Array(rows.length * longest).fill(BigInt(meta.pad));
    const mask = new BigInt64Array(rows.length * longest);
    rows.forEach((row, at) => {
      row.forEach((id, i) => {
        ids[at * longest + i] = BigInt(id);
        mask[at * longest + i] = 1n;
      });
    });
    const { attention } = await session.run({
      input_ids: new ort.Tensor("int64", ids, [rows.length, longest]),
      attention_mask: new ort.Tensor("int64", mask, [rows.length, longest]),
    });
    return rows.map((row, at) => {
      const n = row.length;
      const cut = new Float32Array(n * n);
      for (let i = 0; i < n; i += 1) {
        const from = (at * longest + i) * longest;
        cut.set(attention.data.subarray(from, from + n), i * n);
      }
      return cut;
    });
  }

  // Every stage for each reaction, in the order given: `null` where
  // upstream's service answers `None`, and otherwise
  //   { reaction, ids, vector, confidences, confidence, margin, mapped_rxn }
  // `{ unsupported }` for a format this build does not read.
  async function stages(reactions) {
    const out = reactions.map(() => null);
    const waiting = [];
    reactions.forEach((given, at) => {
      const prepared = chem.prepare(given);
      if (!prepared) return;
      if (prepared.unsupported) {
        out[at] = { unsupported: prepared.unsupported };
        return;
      }
      let ids;
      try {
        ids = Array.from(mapper.encode(prepared.reaction));
      } catch {
        return; // longer than the network has positions for: upstream's raises
      }
      waiting.push({ at, prepared, ids });
    });
    // Like lengths together, so little is padding.
    waiting.sort((a, b) => a.ids.length - b.ids.length || a.at - b.at);
    for (let from = 0; from < waiting.length; ) {
      let to = from + 1;
      while (
        to < waiting.length && to - from < BATCH &&
        (to - from + 1) * waiting[to].ids.length <= BATCH_TOKENS
      ) to += 1;
      const batch = waiting.slice(from, to);
      const attentions = await attend(batch.map((one) => one.ids));
      batch.forEach(({ at, prepared, ids }, i) => {
        try {
          const mapping = JSON.parse(mapper.map(prepared.reaction, JSON.stringify(prepared.graph), attentions[i]));
          const mapped = chem.write(prepared.reaction, mapping.vector);
          if (mapped === null) return;
          out[at] = { reaction: prepared.reaction, ids, ...mapping, mapped_rxn: mapped };
        } catch {
          // What upstream raises on: this reaction is `None`.
        }
      });
      from = to;
    }
    return out;
  }

  // `RXNMapperApi.map_reactions`: `{ mapped_rxn, confidence }` or null for each.
  async function map(reactions) {
    return (await stages(reactions)).map((one) => {
      if (one?.unsupported) throw new Refused(501, `not in this build: ${one.unsupported}, for ${NAME}`);
      return one && { mapped_rxn: one.mapped_rxn, confidence: one.confidence };
    });
  }

  // `expand_one_controller.py`, "reacting atoms computation": for a target
  // as it was asked and each precursor as it is answered, the reaction
  // mapped and the target's atoms that change,
  //   [{ mapped_smiles, reacting_atoms }]
  // An unmapped reaction is `""` and `[]`. The product's side of every
  // `mapped_smiles` is the first's, as upstream writes it once.
  async function reactingAtoms(target, outcomes) {
    if (!outcomes.length) return [];
    const mapped = await map(outcomes.map((outcome) => `${outcome}>>${target}`));
    return reactingFrom(target, mapped.map((one) => one?.mapped_rxn ?? null));
  }

  // The same, from reactions already mapped: the chemistry alone.
  function reactingFrom(target, mapped) {
    const order = chem.outputOrder(target);
    if (!order) throw new Error(`${NAME}: the target ${target} is not a molecule RDKit reads`);
    let product = null;
    return mapped.map((one) => {
      if (!one) return { mapped_smiles: "", reacting_atoms: [] };
      const made = chem.reacting(one, order);
      // Upstream raises here, and the whole expansion fails with it.
      if (!made) throw new Error(`${NAME}: the mapped reaction ${one} could not be renumbered`);
      product ??= made.product;
      return { mapped_smiles: `${made.reactants}>>${product}`, reacting_atoms: made.reacting_atoms };
    });
  }

  return {
    stages,
    map,
    reactingAtoms,
    reactingFrom,
    // Each side of a mapped reaction read and written again by this
    // module's RDKit, maps kept: for a comparison to know two spellings of
    // one mapped reaction by. null where a side cannot be read.
    respell(reaction) {
      const sides = reaction.split(">>").map((side) => chem.respell(side));
      return sides.length === 2 && sides.every((side) => side !== null) ? sides.join(">>") : null;
    },
    rdkit: chem.rdkitVersion(),
    ort: ort.env.versions?.common ?? null,
    // What answered: the graph, by the hash its conversion recorded, and
    // the vocabulary beside it.
    sha256: await sha256(`${meta.graph_sha256}\n${await sha256(metaText)}`),
    memory: { mapping: wasm.memory.buffer.byteLength, chemistry: chem.HEAPU8?.buffer.byteLength ?? null },
  };
}

// -- upstream's requests ------------------------------------------------------------
const BACKENDS = ["indigo", "rxnmapper", "wln"];

// Pydantic models with `extra="forbid"`: `AtomMapInput` of `controller.py`
// and `AtomMapRXNMapperInput` of `rxnmapper.py`.
function read(which, body) {
  if (!body || typeof body !== "object" || Array.isArray(body)) throw new Refused(422, "a JSON object is required");
  const { smiles, backend = "rxnmapper", ...extra } = body;
  if (which !== "controller" && "backend" in body) throw new Refused(422, "backend: extra inputs are not permitted");
  const unknown = Object.keys(extra);
  if (unknown.length) throw new Refused(422, `${unknown[0]}: extra inputs are not permitted`);
  if (smiles === undefined) throw new Refused(422, "smiles: required");
  if (!Array.isArray(smiles) || smiles.some((one) => typeof one !== "string")) {
    throw new Refused(422, "smiles: a list of strings is required");
  }
  if (typeof backend !== "string" || !BACKENDS.includes(backend)) {
    throw new Refused(422, `backend: one of ${BACKENDS.join(", ")} is required`);
  }
  return { smiles, backend };
}

// `mapper()` resolves to the mapper's holder, `{ map, reactingAtoms }`,
// loading it if this is the first asking, or rejects with a `Refused` that
// says why it may not be asked.
export function makeMapper({ mapper }) {
  // `rxnmapper_server.py` and `AtomMapRXNMapperWrapper`: a failure when
  // every reaction is `None`, which is also what no reactions at all are.
  async function rxnmapper({ smiles }) {
    const held = await mapper();
    const outcomes = await held.map(smiles);
    if (outcomes.every((one) => one === null)) {
      return {
        status_code: 500,
        message:
          "Backend error encountered in atom_map/rxnmapper with the following error message " +
          "Error in rxnmapper and all outcomes are None",
        result: null,
      };
    }
    return { status_code: 200, message: "", result: outcomes };
  }

  // `AtomMapController.call_sync`: the mapped reactions alone.
  async function controller(asked) {
    if (asked.backend !== "rxnmapper") {
      throw new Refused(501, `not in this build: the atom mapping backend ${asked.backend}; rxnmapper is`);
    }
    const answered = await rxnmapper(asked);
    // UPSTREAM QUIRK: the controller reads a list out of a failure that
    // has none, which raises, and the gateway answers that with a 500.
    if (answered.result === null) {
      throw new Refused(500, `${NAME}: no reaction could be mapped; upstream's route fails here too, with a 500`);
    }
    return { status_code: 200, message: "", result: answered.result.map((one) => one?.mapped_rxn ?? null) };
  }

  return {
    read,
    // Reject now if the mapper may not be asked; do not load it.
    allowed: () => mapper({ load: false }),
    controller,
    rxnmapper,
    reactingAtoms: async (target, outcomes) => (await mapper()).reactingAtoms(target, outcomes),
  };
}

// The routes, for `gateway.mjs`.
export function mapperRoutes({ mapper, jobs }) {
  const routes = [];
  for (const [prefix, which] of [["atom-map/controller", "controller"], ["atom-map", "controller"], ["atom-map/rxnmapper", "rxnmapper"]]) {
    const asked = (body) => {
      const read = mapper.read(which, body);
      if (which === "controller" && read.backend !== "rxnmapper") {
        throw new Refused(501, `not in this build: the atom mapping backend ${read.backend}; rxnmapper is`);
      }
      return read;
    };
    routes.push({
      method: "POST",
      path: `/api/${prefix}/call-sync`,
      handle: async ({ body }) => mapper[which](asked(body)),
    });
    routes.push({
      method: "POST",
      path: `/api/${prefix}/call-async`,
      // A request that cannot be read, or a mapper that may not be asked,
      // is refused at the door; what the mapper then makes of the
      // reactions is the task's to say.
      handle: async ({ body }) => {
        const read = asked(body);
        await mapper.allowed();
        return jobs.submit(prefix, async () => ({ response: await mapper[which](read) }));
      },
    });
  }
  return routes;
}
