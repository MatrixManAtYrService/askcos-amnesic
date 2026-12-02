// One recorded search of five shapes, and the answers the port owes.
//
// This is the *format* the tree-search comparison runs on, written down once
// where both a build-time check and a person reading can see it:
// `nix/golden/record_mcts.py` writes exactly these fields from inside
// upstream's own process, and `modules/mcts`'s `recorded.rs` reads them. Two
// spellings of one shape drift; a fixture neither side can ignore does not.
//
// The chemistry is `verify/askcos_verify/expander.py`'s table, because that is
// what the comparison actually runs — aspirin down to benzene, with a branch
// that rejoins at phenol and one dead end. The first case's expected answer is
// not invented: it is the tree **upstream itself produced** from this table in
// run 36, kept at `verify/golden/tree_fixed_expander.json`.

const ASPIRIN = "CC(=O)Oc1ccccc1C(=O)O";
const ACETIC = "CC(=O)O";
const ANHYDRIDE = "CC(=O)OC(C)=O";
const SALICYLIC = "O=C(O)c1ccccc1O";
const PHENOL = "Oc1ccccc1";
const BENZENE = "c1ccccc1";
const CHLOROBENZENE = "Clc1ccccc1";
const CARBON_DIOXIDE = "O=C=O";

/** `expander.TABLE`, in its own order: equal UCB scores are broken by it. */
const TABLE = {
  [ASPIRIN]: [
    [ACETIC, SALICYLIC],
    [ANHYDRIDE, SALICYLIC],
  ],
  [SALICYLIC]: [[PHENOL, CARBON_DIOXIDE]],
  [PHENOL]: [[BENZENE], [CHLOROBENZENE]],
  [BENZENE]: [],
};

/** `expander.SCORES`: by rank, so a rank's score never depends on the molecule. */
const SCORES = [0.9, 0.45, 0.2, 0.1];
const PLAUSIBILITY = 0.8;

/** `expander.leaves()`: the precursors the table cannot expand further. */
const LEAVES = [...new Set(Object.values(TABLE).flat(2))]
  .filter((smiles) => !TABLE[smiles]?.length)
  .sort();

/** `expander.outcomes`, as MCTS reads it. */
const expansionsFor = (smiles) =>
  (TABLE[smiles] ?? []).map((precursors, index) => {
    const rank = index + 1;
    const outcome = precursors.join(".");
    const score = SCORES[Math.min(rank, SCORES.length) - 1];
    return {
      outcome,
      average_model_score: score,
      precursor_rank: rank,
      precursor_score: score,
      precursor_properties: {},
      model_metadata: [
        {
          direction: "retro",
          backend: "fixed_expander",
          model_name: "fixed_expander",
          model_score: score,
          normalized_model_score: score,
          rank,
        },
      ],
      reaction_properties: {
        // MCTS keys its reaction nodes on this string, so it has to be the one
        // the precursors and the product spell out — and it is the expander's
        // string, not one the port rebuilds.
        canonical_reaction_smiles: `${outcome}>>${smiles}`,
        mapped_smiles: null,
        plausibility: PLAUSIBILITY,
        reacting_atoms: [],
      },
    };
  });

/** Every chemical the table mentions, target included. */
const CHEMICALS = [...new Set([...Object.keys(TABLE), ...Object.values(TABLE).flat(2)])];

/**
 * The recording: the table's expansions, every price at zero, every history
 * empty, canonicalisation as the identity.
 *
 * Zero prices and empty histories are the `bkms_unpriced` profile the deep
 * case uses, which is what makes `custom_buyables` the only thing that can end
 * the search — so the depth of the tree is an input rather than a discovery.
 */
const baseRecording = () => {
  const recording = {
    expansions: {},
    canonical: {},
    price: {},
    historian: {},
    scscore: {},
  };
  for (const smiles of CHEMICALS) {
    recording.expansions[smiles] = expansionsFor(smiles);
    recording.canonical[smiles] = smiles;
    recording.price[smiles] = { ppg: 0.0, properties: null };
    recording.historian[smiles] = { as_reactant: 0, as_product: 0 };
  }
  // The `.`-joined outcomes are canonicalised too, as whole strings: upstream
  // canonicalises the outcome and then splits it.
  for (const routes of Object.values(TABLE)) {
    for (const precursors of routes) {
      const joined = precursors.join(".");
      recording.canonical[joined] = joined;
    }
  }
  return recording;
};

/** Run 36's options, which is what the comparison submits. */
export const OPTIONS = {
  max_iterations: 25,
  max_depth: 4,
  max_branching: 25,
  exploration_weight: 1.0,
  custom_buyables: LEAVES,
  max_trees: 500,
  max_paths: 200,
  termination_logic: { and: ["buyable"] },
  sorting_metric: "plausibility",
  validate_paths: true,
};

const ROUTE_VIA_ACETIC_AND_BENZENE = [
  `${ACETIC}.${SALICYLIC}>>${ASPIRIN}`,
  `${PHENOL}.${CARBON_DIOXIDE}>>${SALICYLIC}`,
  `${BENZENE}>>${PHENOL}`,
];
const ROUTE_VIA_ACETIC_AND_CHLOROBENZENE = [
  `${ACETIC}.${SALICYLIC}>>${ASPIRIN}`,
  `${CHLOROBENZENE}>>${PHENOL}`,
  `${PHENOL}.${CARBON_DIOXIDE}>>${SALICYLIC}`,
];
const ROUTE_VIA_ANHYDRIDE_AND_BENZENE = [
  `${ANHYDRIDE}.${SALICYLIC}>>${ASPIRIN}`,
  `${PHENOL}.${CARBON_DIOXIDE}>>${SALICYLIC}`,
  `${BENZENE}>>${PHENOL}`,
];
const ROUTE_VIA_ANHYDRIDE_AND_CHLOROBENZENE = [
  `${ANHYDRIDE}.${SALICYLIC}>>${ASPIRIN}`,
  `${CHLOROBENZENE}>>${PHENOL}`,
  `${PHENOL}.${CARBON_DIOXIDE}>>${SALICYLIC}`,
];

export const REQUESTS = [
  // 1. The whole table, as the comparison runs it.
  { target: ASPIRIN, options: OPTIONS, recording: baseRecording() },

  // 2. A hole: the recording does not cover an expansion the search asked
  //    for. Not a difference between implementations — a gap in the input,
  //    and the port has to name it rather than read the absence as a dead
  //    end, which would make the tree smaller for a reason nobody recorded.
  (() => {
    const recording = baseRecording();
    delete recording.expansions[SALICYLIC];
    return { target: ASPIRIN, options: OPTIONS, recording };
  })(),

  // 3. A request for something the port does not do. Upstream would score
  //    the pathways with its Tree-LSTM ranker; refusing is the only honest
  //    answer, since silently skipping it would compare a different question.
  {
    target: ASPIRIN,
    options: { ...OPTIONS, score_trees: true },
    recording: baseRecording(),
  },

  // 4. The catalogue ending the search before the list can deepen it:
  //    salicylic acid priced at $0.23, nothing named. `is_terminal`'s
  //    `buyable()` is `bool(ppg) or smiles in custom_buyables` — an **or** —
  //    so a price terminates it whatever the list says, and every route then
  //    needs acetic acid or the anhydride, neither of which is buyable here.
  //    Run 35 spent fifteen minutes confirming two searches shaped like this
  //    one and reported them as the list's doing.
  (() => {
    const recording = baseRecording();
    recording.price[SALICYLIC] = { ppg: 0.23, properties: null };
    return {
      target: ASPIRIN,
      options: { ...OPTIONS, custom_buyables: [] },
      recording,
    };
  })(),

  // 5. Two numbers that have to survive the round trip bit for bit. Run 52
  //    found, one level down, that `serde_json` without `float_roundtrip` may
  //    be up to 1 ULP out when parsing — and a recorded number crosses JSON
  //    twice: Python writes it, the crate parses it, the crate writes it
  //    back, Python reads it. The crate has its own test for this; the case
  //    is here too because the bridge and the runner sit between the two ends
  //    and neither is in that test.
  (() => {
    const recording = baseRecording();
    const aspirin = recording.expansions[ASPIRIN];
    aspirin[0].average_model_score = 0.9810285568237305;
    aspirin[0].reaction_properties.plausibility = 1.4618436220724287;
    return { target: ASPIRIN, options: OPTIONS, recording };
  })(),
];

export const EXPECTED = [
  {
    outcome: "searched",
    // Run 36's tree, exactly.
    stats: {
      total_iterations: 3,
      total_chemicals: 8,
      total_reactions: 5,
      total_templates: 5,
      total_paths: 4,
    },
    edges: 13,
    // The expander was asked three times, in this order: the target, then the
    // branch UCB preferred, then the one below it.
    asked: [ASPIRIN, SALICYLIC, PHENOL],
    routes: [
      ROUTE_VIA_ACETIC_AND_CHLOROBENZENE,
      ROUTE_VIA_ACETIC_AND_BENZENE,
      ROUTE_VIA_ANHYDRIDE_AND_CHLOROBENZENE,
      ROUTE_VIA_ANHYDRIDE_AND_BENZENE,
    ]
      .map((route) => [...route].sort())
      .sort(),
    // Which chemicals the search stopped at, and at what price. Every price
    // is zero here, so termination came from the list and `trees.py`'s
    // `terminated_by` reads `list` — the thing it exists to say out loud.
    terminal: LEAVES,
  },
  {
    outcome: "incomplete",
    missing: [`expand_one("${SALICYLIC}")`],
  },
  {
    outcome: "refused",
    why: "scoring pathways (score_trees) is not implemented in this crate",
  },
  {
    outcome: "searched",
    stats: {
      total_iterations: 3,
      // Four: the target, both of its precursor pairs' members. Salicylic
      // acid is terminal at a price, so phenol and carbon dioxide below it
      // are never created at all.
      total_chemicals: 4,
      total_reactions: 2,
      total_templates: 2,
      total_paths: 0,
    },
    edges: 6,
    asked: [ASPIRIN, ACETIC, ANHYDRIDE],
    routes: [],
    terminal: [SALICYLIC],
  },
  {
    outcome: "searched",
    stats: {
      total_iterations: 3,
      total_chemicals: 8,
      total_reactions: 5,
      total_templates: 5,
      total_paths: 4,
    },
    edges: 13,
    asked: [ASPIRIN, SALICYLIC, PHENOL],
    routes: [
      ROUTE_VIA_ACETIC_AND_CHLOROBENZENE,
      ROUTE_VIA_ACETIC_AND_BENZENE,
      ROUTE_VIA_ANHYDRIDE_AND_CHLOROBENZENE,
      ROUTE_VIA_ANHYDRIDE_AND_BENZENE,
    ]
      .map((route) => [...route].sort())
      .sort(),
    terminal: LEAVES,
    // Bit for bit what the recording held, on the reaction the fixture moved.
    numbers: {
      reaction: `${ACETIC}.${SALICYLIC}>>${ASPIRIN}`,
      rxn_score_from_model: 0.9810285568237305,
      plausibility: 1.4618436220724287,
    },
  },
];
