// Forward prediction: upstream's `forward_predictor/wldn5`, both of its
// trained models, and the gateway's routes that reach it.
//
// `modules/forward_wldn5` is the two networks and the search between them;
// `nix/chem/forward.cpp` is the chemistry either side. This file is what
// stands between those and a request: the service's one call, the two
// wrappers upstream's gateway puts in front of it, and their routes
//
//   POST /api/forward/controller/call-sync | call-async     wrappers/forward/controller.py
//   POST /api/forward/call-sync            | call-async     the same wrapper's other prefix
//   POST /api/forward/wldn5/call-sync      | call-async     wrappers/forward/wldn5.py
//
// The first is what upstream's frontend asks on its Product Prediction tab
// and for "Predict with conditions". The controller's other two backends
// (`augmented_transformer`, `graph2smiles`) are sequence models that are
// not in this build, and are refused by name.
//
// Environment-neutral: no `fs`, no DOM, no worker. Whoever holds the
// predictor hands it in. In a page that is a worker of its own
// (`forward_worker.mjs`), started when a request first needs it; under node
// it is in the process.
import { Refused } from "../../amnesic/dispatch.mjs";
import { sha256 } from "../../amnesic/digest.mjs";

// Upstream's name for the module, which is the dataset's name in a manifest
// and what a profile names to have it.
export const NAME = "forward_wldn5";
// `available_model_names`, in the order upstream's config lists them.
export const MODELS = ["uspto_500k", "pistachio"];
export const DESCRIPTION = "Forward predictor based on the WLDN5 model";

// UPSTREAM QUIRK: `edit_mol_smiles` asks a bond its type after removing it
// (`nix/chem/forward.cpp`). Upstream's service runs on Linux, where the
// freed bond still reads as what it was.
export const REMOVED_READS_AS_IT_WAS = true;

// The predictor, from an `io` (`assemble.mjs`'s shape: `module`, `text`,
// `bytes`): `{ predict, models, sha256, memory, rdkit }`.
//
// `predict(model, reactants)` is the service's `evaluate` for one request:
// a list holding one list of outcomes, or it throws with what failed.
export async function loadPredictor(io, { removedReadsAsItWas = REMOVED_READS_AS_IT_WAS } = {}) {
  const made = await io.module("module", `${NAME}/${NAME}.js`);
  const wasm = await made.default({ module_or_path: await io.bytes("module", `${NAME}/${NAME}_bg.wasm`) });
  const chem = await (await io.module("forwardChem", "chem.mjs")).default();
  const metaText = await io.text("forward", "meta.json");
  const meta = JSON.parse(metaText);
  const bytes = await io.bytes("forward", "weights.bin");
  const floats = bytes.byteOffset % 4 === 0
    ? new Float32Array(bytes.buffer, bytes.byteOffset, bytes.byteLength / 4)
    : new Float32Array(bytes.slice().buffer);
  const predictor = new made.Predictor(metaText, floats);

  // The stages apart, for a comparison to read: what was read, what was
  // picked, and what was written for each.
  const stages = (model, reactants) => {
    const graphText = chem.wlnGraph(reactants);
    const graph = JSON.parse(graphText);
    const pickedText = predictor.rank(model, graphText);
    const picked = JSON.parse(pickedText);
    const edits = [picked.length];
    for (const one of picked) edits.push(one.edits.length, ...one.edits.flat());
    const written = JSON.parse(chem.wlnProducts(graph.mapped, edits, removedReadsAsItWas));
    return { graph, graphText, picked, pickedText, written };
  };
  return {
    stages,
    predict(model, reactants) {
      const { pickedText, written } = stages(model, reactants);
      return [JSON.parse(made.answer(reactants, pickedText, JSON.stringify(written.products), JSON.stringify(written.fragments)))];
    },
    // How much room the three cuts had (`modules/forward_wldn5`'s
    // `Margins`): for a comparison to know a tie by.
    margins: (model, reactants) => JSON.parse(predictor.margins(model, chem.wlnGraph(reactants))),
    models: JSON.parse(predictor.models()),
    rdkit: chem.rdkitVersion(),
    // What answered: the weights, by the hash their conversion recorded and
    // the build checked.
    sha256: await sha256(`${meta.weights_sha256}\n${await sha256(metaText)}`),
    memory: { networks: wasm.memory.buffer.byteLength, chemistry: chem.HEAPU8?.buffer.byteLength ?? null },
  };
}

// -- upstream's requests ------------------------------------------------------------
//
// Pydantic models with `extra="forbid"`, whose fields may also be spelled in
// camelCase (`schemas/base.py`).
const camel = (name) => name.replace(/_([a-z])/g, (_, letter) => letter.toUpperCase());

function read(body, fields) {
  if (!body || typeof body !== "object" || Array.isArray(body)) throw new Refused(422, "a JSON object is required");
  const given = { ...body };
  const out = {};
  for (const [name, { type, otherwise, among }] of Object.entries(fields)) {
    let value;
    if (name in given) value = given[name];
    else if (camel(name) in given) value = given[camel(name)];
    delete given[name];
    delete given[camel(name)];
    const strings = Array.isArray(value) && value.every((one) => typeof one === "string");
    if (value === undefined || (value === null && otherwise === null)) {
      if (otherwise === undefined) throw new Refused(422, `${name}: required`);
      out[name] = otherwise;
    } else if (type === "string") {
      if (typeof value !== "string") throw new Refused(422, `${name}: a string is required`);
      if (among && !among.includes(value)) throw new Refused(422, `${name}: one of ${among.join(", ")} is required`);
      out[name] = value;
    } else if (type === "strings") {
      if (!strings) throw new Refused(422, `${name}: a list of strings is required`);
      out[name] = value;
    } else if (type === "string or strings") {
      if (typeof value !== "string" && !strings) throw new Refused(422, `${name}: a string or a list of strings is required`);
      out[name] = value;
    }
  }
  const extra = Object.keys(given);
  if (extra.length) throw new Refused(422, `${extra[0]}: extra inputs are not permitted`);
  return out;
}

const BACKENDS = ["augmented_transformer", "graph2smiles", "wldn5"];
const REQUESTS = {
  // `ForwardInput` of `controller.py`.
  controller: {
    backend: { type: "string", otherwise: "wldn5", among: BACKENDS },
    model_name: { type: "string", otherwise: "pistachio" },
    smiles: { type: "strings" },
    reagents: { type: "string", otherwise: "" },
    solvent: { type: "string", otherwise: "" },
  },
  // `ForwardWLDN5Input` of `wldn5.py`. `contexts` is "not used; only for
  // legacy compatibility". UPSTREAM QUIRK: given any, the service adds a
  // string to a list, which raises, and the answer is a failure.
  wldn5: {
    model_name: { type: "string", otherwise: "pistachio", among: MODELS },
    reactants: { type: "string or strings" },
    contexts: { type: "strings", otherwise: null },
  },
};

// What upstream does where this build says why: an exception the gateway
// does not catch, which is a 500.
const fails = (why) => new Refused(500, `${NAME}: ${why}; upstream's route fails here too, with a 500`);

// `predictor()` resolves to the predictor's holder,
//   { predict(model, reactants) -> the service's results, or throws }
// loading it if this is the first asking, or rejects with a `Refused` that
// says why it may not be asked. `weigh(smiles)` is the gateway's own
// `molecular_weight` (`nix/chem/gateway.cpp`'s `exactMolWt`).
export function makeForward({ predictor, weigh }) {
  // `wldn5_server.py`: any exception is caught and answered as a failure.
  const served = async (held, model, reactants, contexts) => {
    try {
      if (!MODELS.includes(model)) throw new Error(`model_name ${model} not supported!`);
      if (contexts?.length) throw new Error("can only concatenate list (not \"str\") to list");
      return { status: "SUCCESS", error: "", results: await held.predict(model, reactants) };
    } catch (error) {
      if (error instanceof Refused) throw error;
      return { status: "FAIL", error: `Error during wldn5 forward prediction: ${String(error?.message ?? error)}`, results: [] };
    }
  };

  // `ForwardWLDN5Wrapper.call_sync`: each reactant asked on its own, the
  // answers joined, and the status the last one's.
  async function wldn5(asked) {
    const list = typeof asked.reactants === "string" ? [asked.reactants] : asked.reactants;
    // UPSTREAM QUIRK: the status is read off a response there was none of.
    if (!list.length) throw fails("no reactants were given");
    const held = await predictor();
    const results = [];
    let last = null;
    for (const reactants of list) {
      last = await served(held, asked.model_name, reactants, asked.contexts);
      results.push(...last.results);
    }
    if (last.status !== "SUCCESS") {
      return {
        status_code: 500,
        message: `Backend error encountered in forward/wldn5 with the following error message ${last.error}`,
        result: null,
      };
    }
    return { status_code: 200, message: "", result: results };
  }

  // `ForwardController.call_sync`.
  async function controller(asked) {
    if (asked.backend !== "wldn5") {
      throw new Refused(501, `not in this build: the forward backend ${asked.backend}; wldn5 is`);
    }
    let smiles = asked.smiles;
    if (asked.reagents) smiles = smiles.map((one) => `${one}.${asked.reagents}`);
    if (asked.solvent) smiles = smiles.map((one) => `${one}.${asked.solvent}`);
    // The wrapper's own input is made here, and a model it has no name for
    // is an exception in the controller.
    if (!MODELS.includes(asked.model_name)) throw fails(`model_name ${JSON.stringify(asked.model_name)} is not one of ${MODELS.join(", ")}`);
    const answered = await wldn5({ model_name: asked.model_name, reactants: smiles, contexts: null });
    if (answered.status_code !== 200) return answered;
    const result = [];
    for (const outcomes of answered.result) {
      const rows = [];
      for (const [i, one] of outcomes.entries()) {
        rows.push({
          rank: i + 1,
          outcome: one.outcome.smiles,
          score: one.score,
          prob: one.prob,
          // `descriptors_util.molecular_weight`: 9999.0 for what will not parse.
          mol_wt: (await weigh(one.outcome.smiles)) ?? 9999.0,
        });
      }
      result.push(rows);
    }
    return { status_code: 200, message: "", result };
  }

  return {
    read: (which, body) => read(body, REQUESTS[which]),
    // Reject now if the predictor may not be asked; do not load it.
    allowed: () => predictor({ load: false }),
    controller,
    wldn5,
  };
}

// The routes, for `gateway.mjs`.
export function forwardRoutes({ forward, jobs }) {
  const routes = [];
  for (const [prefix, which] of [["forward/controller", "controller"], ["forward", "controller"], ["forward/wldn5", "wldn5"]]) {
    routes.push({
      method: "POST",
      path: `/api/${prefix}/call-sync`,
      handle: async ({ body }) => forward[which](forward.read(which, body)),
    });
    routes.push({
      method: "POST",
      path: `/api/${prefix}/call-async`,
      // A request that cannot be read, or a predictor that may not be
      // asked, is refused at the door; what the predictor then makes of
      // the reactants is the task's to say.
      handle: async ({ body }) => {
        const asked = forward.read(which, body);
        if (which === "controller" && asked.backend !== "wldn5") {
          throw new Refused(501, `not in this build: the forward backend ${asked.backend}; wldn5 is`);
        }
        await forward.allowed();
        return jobs.submit(prefix, async () => ({ response: await forward[which](asked) }));
      },
    });
  }
  return routes;
}

// -- the fast filter's own route --------------------------------------------------
//
//   POST /api/fast-filter/call-sync | call-async     wrappers/fast_filter/default.py
//
// which is what "Get reaction score" asks. The filter is the one every
// search already runs on (`modules/fast_filter`); `plausibility(reactants,
// product)` is it, wherever it is.
export function filterRoutes({ plausibility, jobs }) {
  const asked = (body) => {
    if (!body || typeof body !== "object" || Array.isArray(body)) throw new Refused(422, "a JSON object is required");
    const extra = Object.keys(body).filter((key) => key !== "smiles");
    if (extra.length) throw new Refused(422, `${extra[0]}: extra inputs are not permitted`);
    const smiles = body.smiles;
    if (!Array.isArray(smiles) || smiles.some((one) => typeof one !== "string")) throw new Refused(422, "smiles: a list of strings is required");
    return smiles;
  };
  const scored = async (smiles) => {
    // `fast_filter_server.py` reads the first two and raises on fewer,
    // which it catches and answers as a failure.
    if (smiles.length < 2) {
      return {
        status_code: 500,
        message: "Backend error encountered in fast_filter with the following error message a reactant side and a target are required",
        result: null,
      };
    }
    const [reactants, target] = smiles;
    const score = await plausibility(reactants, target);
    return {
      status_code: 200,
      message: "",
      result: { rank: 1.0, outcome: { smiles: target, template_ids: [], num_examples: 0 }, score, prob: score },
    };
  };
  return [
    { method: "POST", path: "/api/fast-filter/call-sync", handle: async ({ body }) => scored(asked(body)) },
    {
      method: "POST",
      path: "/api/fast-filter/call-async",
      handle: async ({ body }) => {
        const smiles = asked(body);
        return jobs.submit("fast-filter", async () => ({ response: await scored(smiles) }));
      },
    },
  ];
}
