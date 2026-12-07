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

// The planner's starting settings. Upstream keeps them in the browser and
// does not count them as a session's; here the template set and the
// iteration bound decide whether a first search runs at all, so they are
// shown, and can be put back to what this build is known to run with.
// Applying replaces what the frontend's own settings panel saved.
const planner = ({ el, runtime, say, reloadApp }) => {
  const defaults = window.amnesicDefaults;
  if (!defaults) return [];
  const now = defaults.starting(localStorage);
  const set = el("select", { id: "amnesic-start-set" },
    ...runtime.info.models.map((name) =>
      el("option", { value: name, ...(name === now.model ? { selected: "" } : {}) }, name)));
  const iterations = el("input", {
    id: "amnesic-start-iterations", type: "number", min: "1", max: "10000", value: String(now.iterations ?? defaults.ITERATIONS),
  });
  const held = runtime.info.models.includes(now.model);
  return [
    el("section", {},
      el("h2", {}, "Planner settings"),
      el("p", { class: "amnesic-note" },
        "What a search starts from. The frontend keeps these in this browser, not in a session file. " +
        "Applying replaces everything saved by its Strategy Settings panel with this build's defaults for the two chosen here."),
      held ? "" : el("p", { class: "amnesic-warn" },
        `The saved settings name ${now.model ?? "no template set"}, which this build does not hold: a search would be refused.`),
      el("p", {},
        el("label", { for: "amnesic-start-set" }, "template set"), set,
        el("label", { for: "amnesic-start-iterations" }, "iterations"), iterations,
        el("button", {
          type: "button",
          onclick: () => {
            const count = Number(iterations.value);
            if (!Number.isInteger(count) || count < 1) return say("iterations has to be a whole number, 1 or more", true);
            defaults.start(localStorage, { model: set.value, iterations: count });
            reloadApp();
            say(`searches start from ${set.value} at ${count} iterations`);
          },
        }, "Apply"))),
  ];
};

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
  panels: planner,
});
Object.assign(window.amnesicShell, shell);
