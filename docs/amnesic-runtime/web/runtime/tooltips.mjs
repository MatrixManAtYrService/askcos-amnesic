// Upstream's tooltips: the texts its gateway serves under `/api/tooltip/`,
// a category a file of `tooltips/` and a name a key of that file's
// `content` (`app.py`). They are upstream's words, copied, and the site's
// build fails where they are no longer the pinned gateway's
// (`nix/frontend`, `tooltipsSame`). A text describes upstream's modules,
// which is not what this build holds: that is the amnesic view's to say.
//
// This file imports nothing.
export const TOOLTIPS = {
  "context": {
    "context_overview": "Overview of the Condition Recommenders\nNeural Network is the legacy (a.k.a. V1) model, using a multi-stage pipeline to predict reagents, solvents, and temperature. (Gao et al. ACS Cent. Sci., 2018, 4, 1465-1476)\nQUARC is the newer (previously known as V2) model, using an improved architecture while also predicting the amounts of reagents and solvents. (Sun et al. Chem. Sci., 2025, 16, 18176-18189)\n"
  },
  "forward": {
    "forward_overview": "Overview of the Forward Predictors\nPredict the most likely major product of a reaction with one of the followings\n1) WLDN5, a graph-edit model based on two WLN networks for predicting bond changes and reranking candidates. (Coley et al. Chem. Sci., 2019, 10, 370-377)\n2) Augmented Transformer, a translation-based Transformer model for SMILES-to-SMILES prediction. (Tetko et al. Nat. Commun., 2020, 11, 5575)\n3) Graph2SMILES, a translation-based model for graph-to-sequence prediction. (Tu et al. J. Chem. Inf. Model., 2022, 62, 15, 3503–3513)\n"
  },
  "solubility": {
    "solubility_overview": "Overview of the Solubility Predictors\n1) SolProp, which computes solubility in water and organic solvents using fundamental thermodynamic equations with machine learning models for solvation free energy, solvation enthalpy, Abraham solute parameters, and aqueous solid solubility at 298 K. (Vermeire et al. J. Am. Chem. Soc., 2022, 144, 24, 10785–10797)\n2) FastSolv, which is derived from the FASTPROP and CHEMPROP architectures and trained on BigSolDB. It's capable of predicting solubility at arbitrary temperatures for a wide range of small molecules in organic solvent. (Attia et al. Nat. Commun., 2025, 16, 7497)\n3) Fusion Cycle, which uses a thermodynamic fusion cycle to combine machine learning predictions of the activity coefficient, fusion enthalpy, and melting point temperature. (Ibrahim et al. J. Am. Chem. Soc., 2025, 147, 49, 45057–45069)\n"
  }
};

// The routes, as upstream makes them: underscores as hyphens, and the text
// as the answer.
export const tooltipRoutes = () =>
  Object.entries(TOOLTIPS).flatMap(([category, content]) =>
    Object.entries(content).map(([name, text]) => ({
      method: "GET",
      path: `/api/tooltip/${category.replaceAll("_", "-")}/${name.replaceAll("_", "-")}`,
      handle: () => text,
    })));
