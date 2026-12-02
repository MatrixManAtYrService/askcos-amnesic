// One recorded Retro* search of five shapes, and the answers the port owes.
//
// This is the *format* the planner's comparison runs on, written down once
// where both a build-time check and a person reading can see it:
// `askcos_verify.searches` assembles exactly these fields from upstream's own
// answer, and `modules/retro_star`'s `recorded.rs` reads them. Two spellings
// of one shape drift; a fixture neither side can ignore does not.
//
// The chemistry is `verify/askcos_verify/expander.py`'s table — the same one
// `nix/mcts/fixture.mjs` uses, so the two planners can be read side by side
// on identical input. The expected answers are **not** the same, and the
// difference is the point: Retro* makes a fresh node per occurrence of a
// chemical, so it asks the expander five times where MCTS asks three, and it
// chooses what to expand by cost rather than by upper confidence bound.
//
// One field MCTS's recording does not carry: `rings`. `number_of_rings` is
// upstream's default value function for this planner (`use_value_network` is
// false in `BuildTreeOptions`), so a ring count is an input to every cost in
// the tree — and it is asked for once per occurrence, terminal chemicals
// included.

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
/** `number_of_rings` for everything the table mentions, as RDKit counts. */
const RINGS = {
  [ASPIRIN]: 1,
  [ACETIC]: 0,
  [ANHYDRIDE]: 0,
  [SALICYLIC]: 1,
  [PHENOL]: 1,
  [BENZENE]: 1,
  [CHLOROBENZENE]: 1,
  [CARBON_DIOXIDE]: 0,
};

const baseRecording = () => {
  const recording = {
    expansions: {},
    canonical: {},
    price: {},
    historian: {},
    scscore: {},
    rings: {},
  };
  for (const smiles of CHEMICALS) {
    recording.expansions[smiles] = expansionsFor(smiles);
    recording.canonical[smiles] = smiles;
    recording.price[smiles] = { ppg: 0.0, properties: null };
    recording.historian[smiles] = { as_reactant: 0, as_product: 0 };
    recording.rings[smiles] = RINGS[smiles];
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

/** The options the comparison submits.
 *
 * No `exploration_weight`: upstream's `BuildTreeOptions` has one for this
 * planner too and its controller never reads it, so the port does not accept
 * it. `use_value_network` is false, which is upstream's default and what makes
 * `number_of_rings` the value function.
 */
export const OPTIONS = {
  max_iterations: 25,
  max_depth: 4,
  max_branching: 25,
  custom_buyables: LEAVES,
  max_trees: 500,
  max_paths: 200,
  termination_logic: { and: ["buyable"] },
  sorting_metric: "plausibility",
  validate_paths: true,
  use_value_network: false,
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

  // 2. A hole: the recording does not cover a **ring count** the planner
  //    asked for. Not a difference between implementations — a gap in the
  //    input — and the one kind of hole this planner has that MCTS does not,
  //    since MCTS never asks. Benzene is terminal and is asked about anyway,
  //    because upstream calls the value function before it looks at
  //    `terminal`.
  (() => {
    const recording = baseRecording();
    delete recording.rings[BENZENE];
    return { target: ASPIRIN, options: OPTIONS, recording };
  })(),

  // 3. A request for the value network, which is a component of its own with
  //    its own weights. Refusing is the only honest answer: standing
  //    `number_of_rings` in for it would compare a different search, and
  //    every cost in the tree depends on which one answered.
  {
    target: ASPIRIN,
    options: { ...OPTIONS, use_value_network: true },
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
    stats: {
      // Five, not MCTS's three: salicylic acid and phenol are each reached
      // twice and are a fresh node each time, so each is expanded twice.
      total_iterations: 5,
      // The counts come off *sets* of SMILES, so the repeats do not inflate
      // them, and the collapsed graph is the whole table either way.
      total_chemicals: 8,
      total_reactions: 5,
      total_templates: 5,
      total_paths: 4,
    },
    edges: 13,
    // The clearest signature of the difference between the two planners.
    asked: [ASPIRIN, SALICYLIC, PHENOL, SALICYLIC, PHENOL],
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
    missing: [`rings("${BENZENE}")`],
  },
  {
    outcome: "refused",
    why: "the value network is not implemented in this crate",
  },
  {
    outcome: "searched",
    stats: {
      total_iterations: 3,
      // Four: the target and the three distinct precursors. Salicylic acid is
      // terminal at a price, so phenol and carbon dioxide below it are never
      // created — and it is terminal in **both** of its occurrences, which is
      // why neither of them is expanded.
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
      total_iterations: 5,
      total_chemicals: 8,
      total_reactions: 5,
      total_templates: 5,
      total_paths: 4,
    },
    edges: 13,
    asked: [ASPIRIN, SALICYLIC, PHENOL, SALICYLIC, PHENOL],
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
