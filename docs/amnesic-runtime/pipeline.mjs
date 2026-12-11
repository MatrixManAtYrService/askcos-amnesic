// The candidate's retro step, and a digest of its answer.
//
// Shared by the browser page and the node-side digest command, so that the
// two differ in exactly one thing: where the logits come from. In the browser
// that is ONNX Runtime Web; under node it is the recomputed logits file, which
// onnxruntime-python produced. Comparing the digests therefore compares the
// two inference backends over the same graph, and nothing else.
//
// `logitsFor` is the only injected part: (canonical, bits) -> Float32Array.

// A molecule's answer, reduced to something comparable across backends: the
// applied templates in rank order, and each one's precursors as a set.
//
// The rank *numbers* are kept beside the answer rather than inside it. A
// template's rank counts every template above it, applied or not, so two
// unapplied templates whose logits differ in the seventh decimal can swap and
// move a returned template's number by one without changing a single
// precursor. That is a property of the inference backend's arithmetic, not of
// the answer, so it is reported separately instead of failing a comparison.
export function shape(response) {
  const byRank = new Map();
  response.templates.forEach((template, i) => {
    const rank = template.template_rank;
    if (!byRank.has(rank)) byRank.set(rank, { id: template._id, rank, precursors: [] });
    byRank.get(rank).precursors.push(response.reactants[i]);
  });
  const ordered = [...byRank.values()].sort((a, b) => a.rank - b.rank);
  return {
    templates: ordered.map(({ id, precursors }) => ({
      id,
      precursors: [...new Set(precursors)].sort(),
    })),
    ranks: ordered.map(({ rank }) => rank),
  };
}

export function makeCandidate({ chem, templRel, templatesText, logitsFor, meta }) {
  const set = new templRel.TemplateSet(templatesText);

  // rdchiral through the chemistry module, as the module's callback wants it.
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

  return {
    templateCount: set.length,
    async run(smiles, options = "{}") {
      const started = now();
      const canonical = chem.canonSmiles(smiles, true);
      if (!canonical) return { smiles, canonical: "", error: "this RDKit cannot parse it" };
      const bits = chem.morganBits(
        canonical, meta.radius, meta.fp_size, meta.use_chirality
      );
      const afterChemistry = now();
      const logits = await logitsFor(canonical, bits ?? []);
      const afterInference = now();
      const response = JSON.parse(set.predict(canonical, logits, options, apply));
      const finished = now();
      const { templates, ranks } = shape(response);
      return {
        smiles,
        canonical,
        bits: (bits ?? []).length,
        // The bits themselves, not just how many: two arms that disagree here
        // are not answering the same question, and a count cannot show that.
        fp: [...(bits ?? [])],
        templates,
        ranks,
        precursors: response.reactants.length,
        ms: {
          fingerprint: afterChemistry - started,
          inference: afterInference - afterChemistry,
          templates: finished - afterInference,
          total: finished - started,
        },
      };
    },
  };
}

const now = () =>
  typeof performance === "object" ? performance.now() : Number(process.hrtime.bigint()) / 1e6;

// One line per molecule, the comparable part only: no timings, no counts that
// follow from the shape. Hashing is done by the caller, which has a digest
// function to hand (crypto.subtle in a browser, node:crypto under node).
export function digestInput(result) {
  return JSON.stringify({
    smiles: result.smiles,
    canonical: result.canonical,
    bits: result.bits,
    error: result.error ?? null,
    templates: result.templates ?? null,
  });
}

// One case of a digest, written the same way by the page and by the node-side
// command so the two files can be compared field for field.
//
// It carries both a summary and the detail: `sha` says at a glance whether two
// runs of the candidate agree (which is all `diff_digest.py` needs), while
// `fp` and `answers` are the entries a lens reads to say *how* two arms
// differ. `sha` is still taken over `digestInput`, unchanged, so digests
// recorded before the detail existed remain comparable with ones recorded
// after.
export function digestCase(smiles, result, sha) {
  return {
    smiles,
    canonical: result.canonical,
    bits: result.bits ?? 0,
    fp: result.fp ?? [],
    templates: result.templates?.length ?? 0,
    answers: result.templates ?? [],
    precursors: result.precursors ?? 0,
    ranks: (result.ranks ?? []).join(","),
    error: result.error ?? null,
    sha,
  };
}

export function parseCorpus(text) {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line && !line.startsWith("#"));
}
