// Reaction conditions: upstream's `context_recommender`, its v1 model.
//
// `modules/context_recommender` is the network and the search around it.
// This file is what stands between that and a request: the fingerprints a
// reaction is asked by, upstream's two request shapes, and its routes
//
//   POST /api/context-recommender/v1/condition-uncleaned/call-sync | call-async
//   POST /api/context-recommender/v1/condition-cleaned/call-sync   | call-async
//
// which are `wrappers/context_recommender/default_uncleaned.py` and
// `default_cleaned.py`. The first is what upstream's frontend asks on its
// Condition Recommendation tab. The module's other four routes are its v2
// models, which are not in this build, and stay the dispatcher's 501.
//
// Environment-neutral: no `fs`, no DOM, no worker. Whoever holds the model
// hands it in. In a page that is a worker of its own
// (`context_worker.mjs`), started when a request first needs it; under node
// it is in the process.
import { Refused } from "../../amnesic/dispatch.mjs";
import { sha256 } from "../../amnesic/digest.mjs";

// Upstream's name for the module, which is the dataset's name in a manifest
// and what a profile names to have it.
export const NAME = "context_recommender";

// What upstream does where this build says why: the module's route raises
// and answers 500, and the gateway, which expects JSON, fails on that.
const fails = (why) => new Refused(500, `${NAME}: ${why}; upstream's route fails here too, with a 500`);

// The two fingerprints of a reaction, as `smiles_to_fp` makes them: each
// side parsed, its atom maps cleared, written once, and that fingerprinted.
// `params` are the model's own: `{ fp_len, fp_radius, use_chirality }`.
// `{ product, reactants }`, each the on bits, ascending.
export function reactionBits(chem, params, smiles) {
  // `rsmi, _, psmi = smiles.split(">")`: anything but three parts raises.
  const parts = String(smiles).split(">");
  if (parts.length !== 3) throw fails(`${JSON.stringify(smiles)} is not reactants>agents>product`);
  const side = (text, what) => {
    const plain = chem.unmappedSmiles(text);
    if (plain === null) throw fails(`the ${what} ${JSON.stringify(text)} cannot be read`);
    // `mol_smi_to_morgan_fp` answers the zero vector for what it cannot
    // fingerprint. What was just written is read back, so that is not met.
    const bits = chem.morganBits(plain, params.fp_radius, params.fp_len, params.use_chirality);
    return bits ? Array.from(bits) : [];
  };
  return { reactants: side(parts[0], "reactants"), product: side(parts[2], "product") };
}

// The model, from an `io` (`assemble.mjs`'s shape: `module`, `text`,
// `bytes`): `{ recommender, params, sha256, memory }`, the last the size of
// the module's WASM memory with the model in it.
export async function loadRecommender(io) {
  const made = await io.module("module", `${NAME}/${NAME}.js`);
  const wasm = await made.default({ module_or_path: await io.bytes("module", `${NAME}/${NAME}_bg.wasm`) });
  const metaText = await io.text("context", "meta.json");
  const meta = JSON.parse(metaText);
  const bytes = await io.bytes("context", "weights.bin");
  // The file is little-endian f32, which is what every machine a browser
  // runs on is. A view where the bytes are aligned, so that 155 MB is not
  // copied here before it is copied into the module's memory.
  const floats = bytes.byteOffset % 4 === 0
    ? new Float32Array(bytes.buffer, bytes.byteOffset, bytes.byteLength / 4)
    : new Float32Array(bytes.slice().buffer);
  const recommender = new made.Recommender(metaText, floats);
  return {
    recommender,
    params: { fp_len: meta.fp_len, fp_radius: meta.fp_radius, use_chirality: meta.use_chirality, use_features: meta.use_features },
    // What answered: the weights, by the hash their conversion recorded and
    // the build checked, and the labels and solvent scores beside them.
    sha256: await sha256(`${meta.weights_sha256}\n${await sha256(metaText)}`),
    memory: wasm.memory.buffer.byteLength,
  };
}

// -- upstream's requests ------------------------------------------------------------
//
// Pydantic models with `extra="forbid"`, whose fields may also be spelled in
// camelCase (`schemas/base.py`).
const camel = (name) => name.replace(/_([a-z])/g, (_, letter) => letter.toUpperCase());
const TRUE = ["1", "on", "t", "true", "y", "yes"];
const FALSE = ["0", "off", "f", "false", "n", "no"];

function read(body, fields) {
  if (!body || typeof body !== "object" || Array.isArray(body)) throw new Refused(422, "a JSON object is required");
  const given = { ...body };
  const out = {};
  for (const [name, { type, otherwise }] of Object.entries(fields)) {
    let value;
    if (name in given) value = given[name];
    else if (camel(name) in given) value = given[camel(name)];
    delete given[name];
    delete given[camel(name)];
    if (value === undefined) {
      if (otherwise === undefined) throw new Refused(422, `${name}: required`);
      out[name] = otherwise;
    } else if (type === "string") {
      if (typeof value !== "string") throw new Refused(422, `${name}: a string is required`);
      out[name] = value;
    } else if (type === "integer") {
      const number = typeof value === "string" && /^\s*[-+]?\d+\s*$/.test(value) ? Number(value) : value;
      if (typeof number !== "number" || !Number.isInteger(number)) throw new Refused(422, `${name}: a whole number is required`);
      out[name] = number;
    } else if (type === "boolean") {
      const said = typeof value === "string" ? value.toLowerCase() : String(value);
      if (typeof value === "boolean") out[name] = value;
      else if (TRUE.includes(said)) out[name] = true;
      else if (FALSE.includes(said)) out[name] = false;
      else throw new Refused(422, `${name}: true or false is required`);
    } else if (type === "strings") {
      if (!Array.isArray(value) || value.some((one) => typeof one !== "string")) throw new Refused(422, `${name}: a list of strings is required`);
      out[name] = value;
    }
  }
  const extra = Object.keys(given);
  if (extra.length) throw new Refused(422, `${extra[0]}: extra inputs are not permitted`);
  return out;
}

const REQUESTS = {
  // `ContextRecommenderInput` of `default_uncleaned.py`.
  uncleaned: {
    smiles: { type: "string" },
    n_conditions: { type: "integer", otherwise: 10 },
    with_smiles: { type: "boolean", otherwise: false },
    return_scores: { type: "boolean", otherwise: true },
  },
  // `ContextRecommenderInput` of `default_cleaned.py`. `reagents` is
  // required and then not used: the model's `recommend` says so itself.
  cleaned: {
    smiles: { type: "string" },
    reagents: { type: "strings" },
    n_conditions: { type: "integer", otherwise: 10 },
  },
};

// `model()` resolves to the model's holder,
//   { params, uncleaned(product, reactants, n, withSmiles, returnScores) -> JSON text,
//     cleaned(product, reactants, n) -> JSON text }
// loading it if this is the first asking, or rejects with a `Refused` that
// says why it may not be asked. `bitsOf(smiles, params)` is `reactionBits`
// wherever the chemistry is.
export function makeConditions({ model, bitsOf }) {
  const answered = (result) => ({ status_code: 200, message: "", result });
  const from = async (work) => {
    try {
      return JSON.parse(await work());
    } catch (error) {
      if (error instanceof Refused) throw error;
      // The model's own refusals: two conditions that score alike.
      throw fails(String(error?.message ?? error));
    }
  };
  return {
    read: (which, body) => read(body, REQUESTS[which]),
    // Reject now if the model may not be asked; do not load it.
    allowed: () => model({ load: false }),
    async uncleaned(asked) {
      const held = await model();
      const { product, reactants } = await bitsOf(asked.smiles, held.params);
      return answered(await from(() =>
        held.uncleaned(Uint32Array.from(product), Uint32Array.from(reactants), asked.n_conditions, asked.with_smiles, asked.return_scores)));
    },
    async cleaned(asked) {
      const held = await model();
      const { product, reactants } = await bitsOf(asked.smiles, held.params);
      return answered(await from(() => held.cleaned(Uint32Array.from(product), Uint32Array.from(reactants), asked.n_conditions)));
    },
  };
}

// The routes, for `gateway.mjs`.
export function conditionRoutes({ conditions, jobs }) {
  const routes = [];
  for (const which of ["uncleaned", "cleaned"]) {
    const path = `/api/context-recommender/v1/condition-${which}`;
    routes.push({
      method: "POST",
      path: `${path}/call-sync`,
      handle: async ({ body }) => conditions[which](conditions.read(which, body)),
    });
    routes.push({
      method: "POST",
      path: `${path}/call-async`,
      // A request that cannot be read, or a model that may not be asked, is
      // refused at the door, as the gateway's validation is; what the model
      // then makes of a reaction is the task's to say.
      handle: async ({ body }) => {
        const asked = conditions.read(which, body);
        await conditions.allowed();
        return jobs.submit(`context-recommender/v1/condition-${which}`, async () => ({ response: await conditions[which](asked) }));
      },
    });
  }
  return routes;
}
