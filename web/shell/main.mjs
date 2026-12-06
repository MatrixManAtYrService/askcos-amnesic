// ASKCOS in the shell: upstream's frontend as the application, this
// project's runtime behind both views.
//
// The runtime starts here and not in the frontend's page, which finds it on
// `window.parent.amnesicShell` (`web/frontend/boot.js`). So a search made in
// the askcos view is in the store the amnesic view saves, and a file loaded
// in the amnesic view is what the askcos view lists.
import { startShell } from "../../amnesic/shell.mjs";
import { bootTab } from "../runtime/tab.mjs";

const base = new URL("/amnesic-runtime/", location.href).href;
const MODEL = "bkms_metabolic";

// Upstream's 35 modules are not listed here yet; this is what the build has.
const capabilities = () => [
  { name: "one-step retrosynthesis", state: "here", why: `template relevance, ${MODEL} only` },
  { name: "tree search (MCTS, Retro*)", state: "here", why: "bounded by iterations; Retro* without its value network" },
  { name: "plausibility filter, SCScore, prices", state: "here", why: "" },
  { name: "structure drawings", state: "partly", why: "RDKit's drawer; no abbreviations, highlighting or PNG" },
  { name: "reaction precedents (historian)", state: "not here", why: "answers zero; the counts are not shipped" },
  { name: "atom mapping, reacting atoms", state: "not here", why: "needs an atom mapper" },
  { name: "forward prediction, conditions, solubility, selectivity", state: "not here", why: "not ported" },
];

const booted = bootTab({ base, model: MODEL });
// Set before the iframe is made, since the frontend's boot script looks for
// it as its page starts.
window.amnesicShell = { booted, base };
const start = location.hash.length > 1 ? location.hash.slice(1) : "/";
const shell = startShell({
  root: document.body,
  app: { name: "askcos", src: start.startsWith("/") ? start : "/" },
  tab: booted,
  capabilities,
});
Object.assign(window.amnesicShell, shell);
