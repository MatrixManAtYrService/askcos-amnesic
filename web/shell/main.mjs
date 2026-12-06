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
// Upstream's 35 modules are not listed here yet; this is what the build has.
let sets = [];
const capabilities = () => [
  { name: "one-step retrosynthesis", state: "here", why: `template relevance: ${sets.join(", ") || "not yet known"}` },
  { name: "tree search (MCTS, Retro*)", state: "here", why: "bounded by iterations; Retro* without its value network" },
  { name: "plausibility filter, SCScore, prices", state: "here", why: "" },
  { name: "structure drawings", state: "partly", why: "RDKit's drawer; no abbreviations, highlighting or PNG" },
  { name: "reaction precedents (historian)", state: "not here", why: "answers zero; the counts are not shipped" },
  { name: "atom mapping, reacting atoms", state: "not here", why: "needs an atom mapper" },
  { name: "forward prediction, conditions, solubility, selectivity", state: "not here", why: "not ported" },
];

const booted = bootTab({ base });
booted.then((tab) => {
  sets = tab.info.models;
}, () => {});
// Set before the iframe is made, since the frontend's boot script looks for
// it as its page starts.
window.amnesicShell = { booted, base };
const start = location.hash.length > 1 ? location.hash.slice(1) : "/";

// The frontend draws every structure through its service worker
// (`web/frontend/sw.js`), and registers that worker only once its own page
// has loaded: on a first visit the first structures are asked for with
// nobody to answer. A frame made after the worker is active is controlled
// from its first request, so the worker is registered here, as the frontend
// would, and the frame waits for it. Not for ever: a browser that refuses
// the worker still gets the frontend, without drawings.
const worker =
  "serviceWorker" in navigator
    ? Promise.race([
        navigator.serviceWorker.register("/sw.js", { scope: "/" }).then(() => navigator.serviceWorker.ready),
        new Promise((resolve) => setTimeout(resolve, 60_000)),
      ])
    : null;
const shell = startShell({
  root: document.body,
  app: { name: "askcos", src: start.startsWith("/") ? start : "/", before: worker },
  tab: booted,
  capabilities,
});
Object.assign(window.amnesicShell, shell);
