// One expansion, live: the ported `expand_one` over the tab's own services.
//
// `modules/expand_one` replays a recording of its callees and names what the
// recording lacks. This file is the other half: it answers those questions
// from the services a tab has — the chemistry module, the template model, the
// filter, the scorer, the catalogue — and `amnesic/replay.mjs` runs the two to
// a fixed point. Nothing in the crate changes; see `recorded.rs` for why the
// replay seam exists and PLAN.md phase 6 for why it is also the live one.
//
// Environment-neutral: no `fs`, no DOM. Whoever loads the modules (node here,
// a worker in the page) hands them in.
//
// Every answer is given the way the component's own verified runner gives it
// (`nix/browser/pipeline.mjs`, `nix/fast_filter/run.mjs`, `nix/scscore/run.mjs`,
// `nix/pricer/run.mjs`), because those are the paths the comparisons under
// docs/equivalence/ measured.
import { replayToFixpoint } from "../../amnesic/replay.mjs";

// The crate reports a miss as `what("key")`, the key in Rust's `Debug`
// spelling. For the ASCII a SMILES is made of, that is a JSON string literal.
export function parseMissing(text) {
  const match = /^([a-z_]+)\((".*")\)$/s.exec(text);
  if (!match) throw new Error(`not a missing answer this runtime can read: ${text}`);
  let key;
  try {
    key = JSON.parse(match[2]);
  } catch {
    throw new Error(`a missing answer whose key is not plain text: ${text}`);
  }
  return { what: match[1], key };
}

export class Unavailable extends Error {}

export const emptyRecording = () => ({
  canonical: {},
  retro: {},
  plausibility: {},
  scscore: {},
  price: {},
  rms_molwt: {},
  num_rings: {},
  shape: {},
});

const now = () =>
  typeof performance === "object" ? performance.now() : Number(process.hrtime.bigint()) / 1e6;

// `deps`:
//   chem              the Emscripten chemistry module
//   plannerChem       the same module built on the planners' RDKit; `chem` if absent
//   templateSets      { [model name]: () => a promise for { set, meta, logitsFor(bits) -> Float32Array } }
//                     A set is loaded when a question first names it.
//   filter, filterMeta   modules/fast_filter's Filter and its meta.json
//   scorer, scorerMeta   modules/scscore's Scorer and its meta.json
//   prices(smiles[])  -> Promise<[{ ppg }]>, one per molecule, in order
export function makeServices(deps) {
  const { chem, templateSets, filter, filterMeta, scorer, scorerMeta, prices } = deps;
  // Precedent counts, for a search: zero where a runtime holds none.
  const precedents = deps.precedents ?? (async (list) => list.map(() => ({ as_reactant: 0, as_product: 0 })));
  const plannerChem = deps.plannerChem ?? chem;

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

  const dense = (bits, width) => {
    const fp = new Float32Array(width);
    for (const bit of bits) fp[bit] = 1;
    return fp;
  };

  // As `nix/fast_filter/run.mjs`: whatever string it is given, uncanonicalised.
  const filterFp = (part) => {
    const bits = chem.morganBits(
      part, filterMeta.fp_radius, filterMeta.fp_len, filterMeta.use_chirality
    );
    return bits ? dense(bits, filterMeta.fp_len) : null;
  };

  // As `nix/scscore/run.mjs`: canonicalised first.
  const scorerFp = (part) => {
    const canonical = chem.canonSmiles(part, true);
    if (!canonical) return null;
    const bits = chem.morganBits(
      canonical, scorerMeta.fp_radius, scorerMeta.fp_len, scorerMeta.use_chirality
    );
    return bits ? dense(bits, scorerMeta.fp_len) : null;
  };

  const readable = (what, smiles, value) => {
    if (value === null || value === undefined) {
      // Upstream raises here (`MolFromSmiles` gave None). The crate only asks
      // about precursors it has already canonicalised, so reaching this means
      // the two chemistry calls disagree about one string.
      throw new Error(`${what}: the chemistry module cannot read ${JSON.stringify(smiles)}`);
    }
    return value;
  };

  const answer = {
    canonicalize(recording, smiles) {
      recording.canonical[smiles] = chem.canonSmiles(smiles, true) || null;
    },

    // The key is `<smiles> <backend>|<model>|<max templates>|<max cum prob>`.
    async retro(recording, key) {
      const space = key.indexOf(" ");
      const smiles = key.slice(0, space);
      const option = key.slice(space + 1);
      const [backend, model, maxTemplates, maxCumProb] = option.split("|");
      if (backend !== "template_relevance") {
        throw new Unavailable(`the retro backend ${backend} is not in this build`);
      }
      if (!templateSets[model]) {
        throw new Unavailable(
          `the template set ${model} is not in this build; it has ${Object.keys(templateSets).join(", ") || "none"}`
        );
      }
      const { set, meta, logitsFor } = await templateSets[model]();
      // As `nix/browser/pipeline.mjs`: canonicalise, fingerprint, rank, apply.
      const canonical = chem.canonSmiles(smiles, true);
      if (!canonical) {
        recording.retro[option] = [];
        return;
      }
      const bits = chem.morganBits(canonical, meta.radius, meta.fp_size, meta.use_chirality);
      const logits = await logitsFor(bits ?? []);
      const response = JSON.parse(
        set.predict(
          canonical,
          logits,
          JSON.stringify({
            max_num_templates: Number(maxTemplates),
            max_cum_prob: Number(maxCumProb),
          }),
          apply
        )
      );
      // The gateway's `RetroController.convert_response` for this backend:
      // one result per reactant, the score under both names.
      recording.retro[option] = response.reactants.map((outcome, i) => ({
        outcome,
        model_score: response.scores[i],
        normalized_model_score: response.scores[i],
        // Null for the reason `nix/golden/record_expand_one.py` gives: the
        // rerank's lookup of it is dead on every search path.
        template_necessary_reagent: null,
      }));
    },

    plausibility(recording, reaction) {
      recording.plausibility[reaction] = filter.scoreReaction(reaction, filterFp);
    },

    scscore(recording, smiles) {
      recording.scscore[smiles] = scorer.scoreSmiles(smiles, scorerFp);
    },

    rms_molwt(recording, smiles) {
      recording.rms_molwt[smiles] = readable("rms_molwt", smiles, chem.rmsMolwt(smiles));
    },

    num_rings(recording, smiles) {
      recording.num_rings[smiles] = readable("num_rings", smiles, chem.numRings(smiles));
    },

    shape(recording, smiles) {
      const found = chem.shape(smiles);
      recording.shape[smiles] = found
        ? {
            heavy_atoms: found.heavyAtoms,
            nonaromatic_ring_bonds: found.nonaromaticRingBonds,
            chiral_centers: found.chiralCenters,
          }
        : null;
    },
  };

  // What was asked and what it cost, by kind. The trace a debug panel reads.
  const spent = {};
  const charge = (what, count, ms) => {
    const entry = (spent[what] ??= { asked: 0, ms: 0 });
    entry.asked += count;
    entry.ms += ms;
  };

  async function fill(recording, missing) {
    const wants = missing.map(parseMissing);
    // Prices go to the catalogue as one query, the way the pricer's runner
    // asks, rather than one query per fragment.
    const priced = wants.filter((want) => want.what === "price").map((want) => want.key);
    if (priced.length > 0) {
      const started = now();
      const answers = await prices(priced);
      if (answers.length !== priced.length) {
        throw new Error(`asked for ${priced.length} price(s) and got ${answers.length}`);
      }
      priced.forEach((smiles, i) => {
        recording.price[smiles] = {
          ppg: answers[i].ppg,
          // Empty on the search path, as upstream's `_price_fragment` leaves it.
          source: "",
          substituted: false,
        };
      });
      charge("price", priced.length, now() - started);
    }
    for (const { what, key } of wants) {
      if (what === "price") continue;
      const one = answer[what];
      if (!one) throw new Error(`the port asked for ${what}, which this runtime does not answer`);
      const started = now();
      await one(recording, key);
      charge(what, 1, now() - started);
    }
  }

  return {
    fill,
    spent,
    charge,
    // The same services by name, for a caller one level up (`search.mjs`),
    // which asks some of the same questions with different spellings.
    prices,
    precedents,
    scscore: (smiles) => scorer.scoreSmiles(smiles, scorerFp),
    // `Chem.MolToSmiles(Chem.MolFromSmiles(x), isomericSmiles=True)`: no
    // atom-map clearing, which is the search's canonical form and not
    // `expand_one`'s.
    //
    // Both are the planner's questions, and upstream's planners answer them
    // with a newer RDKit than the one its models fingerprint with: it refuses
    // molecules the older one reads (a five-valent phosphorus, for one) and
    // spells some stereocentres the other way round. So they go to
    // `plannerChem` when there is one.
    canonicalPlain: (smiles) => plannerChem.canonSmiles(smiles, false) || null,
    numRings: (smiles) => plannerChem.numRings(smiles),
  };
}

// The port's answer in the shape upstream's `expand_one` returns, which is
// what a search is handed. Upstream's last block moves every key it does not
// keep at the top level into `precursor_properties` or `reaction_properties`
// by name (`PRECURSOR_PROPS`, `FINAL_RESULT_KEYS`); this writes the result of
// that directly.
//
// `canonical_reaction_smiles` is the string a search keys a reaction node on,
// so it is upstream's spelling exactly: canonical precursors, `>>`, the
// product's canonical form.
//
// Two things upstream carries are not here, and nothing on a search path
// reads either: `model_metadata[].source.template`, the template's own
// record, and the real `attributes`. The page will want the first to show a
// template beside a step.
export function upstreamResults(expanded) {
  const { answer, request } = expanded;
  if (answer.outcome !== "expanded") return null;
  const product = request.recording.canonical[request.smiles];
  return answer.expansion.outcomes.map((outcome) => ({
    outcome: outcome.outcome,
    average_model_score: outcome.average_model_score,
    precursor_score: outcome.precursor_score,
    precursor_rank: outcome.precursor_rank,
    model_metadata: outcome.contributors.map((c) => ({
      model_score: c.model_score,
      normalized_model_score: c.normalized_model_score,
      direction: "retro",
      backend: c.backend,
      model_name: c.model_name,
      attributes: {},
      rank: c.rank,
      source: { template: null, reaction_data: null },
    })),
    precursor_properties: {
      scscore: outcome.scscore,
      rms_molwt: outcome.rms_molwt,
      num_rings: outcome.num_rings,
      precursor_prices: Object.fromEntries(
        outcome.prices.map((price) => [price.fragment, { ppg: price.ppg, source: price.source }])
      ),
    },
    reaction_properties: {
      canonical_reaction_smiles: `${outcome.outcome}>>${product}`,
      plausibility: outcome.plausibility,
      mapped_smiles: "",
      reacting_atoms: [],
    },
  }));
}

// Expand one molecule. `expandOne` is the wasm-bindgen module of
// `modules/expand_one`. Returns the crate's own `Answer` (`expanded` or
// `refused`), the recording that produced it, and how many rounds it took.
export async function expandLive(expandOne, services, smiles, options = {}) {
  const { value, recording, rounds } = await replayToFixpoint({
    recording: emptyRecording(),
    run(recording) {
      const text = expandOne.expandRecorded(JSON.stringify({ smiles, options, recording }));
      const answered = JSON.parse(text);
      // The crate's own text is kept beside the parsed answer: it is what a
      // replay of this recording writes, byte for byte, and re-serialising it
      // here would spell `0.0` as `0`.
      return answered.outcome === "incomplete"
        ? { done: false, missing: answered.missing }
        : { done: true, value: { answer: answered, text } };
    },
    fill: services.fill,
    limit: 64,
  });
  return { ...value, request: { smiles, options, recording }, rounds };
}
