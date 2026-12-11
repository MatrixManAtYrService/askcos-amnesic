// ASKCOS in the shell: upstream's frontend as the application, this
// project's runtime behind both views.
//
// The runtime starts here and not in the frontend's page, which finds it on
// `window.parent.amnesicShell` (`web/frontend/boot.js`). So a search made in
// the askcos view is in the store the amnesic view saves, and a file loaded
// in the amnesic view is what the askcos view lists.
import { startShell } from "../../amnesic/shell.mjs";
import { bootTab } from "../runtime/tab.mjs";
import { startInit } from "./init.mjs";

// The shell is `amnesic/index.html` under wherever the site is served.
const site = new URL("../", location.href);
const base = new URL("amnesic-runtime/", site).href;
// What this build has of upstream: every module upstream can start, by
// upstream's name, as the site's build wrote it (`/amnesic-modules.json`,
// checked against upstream's own list), after the parts of the gateway that
// are not modules.
let modules = [];
fetch(new URL("amnesic-modules.json", site))
  .then((response) => (response.ok ? response.json() : []))
  .then((listed) => {
    modules = listed;
  }, () => {});
const capabilities = () => [
  { name: "prices (the buyables catalogue)", state: "here", why: "" },
  { name: "saved results", state: "here", why: "in the session, not on a server" },
  { name: "structure drawings", state: "partly", why: "a molecule is abbreviated as upstream abbreviates it; no highlighting, annotations, alignment or PNG" },
  { name: "reaction precedents (historian)", state: "here", why: "counts from the corpora chosen on the first screen; zero for a corpus not chosen" },
  ...[...modules].sort((a, b) => (a.state === b.state ? 0 : a.state === "here" ? -1 : 1)),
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
    id: "amnesic-start-iterations", type: "number", min: "1", max: "10000", placeholder: "30 s", value: now.iterations === null ? "" : String(now.iterations),
  });
  const held = runtime.info.models.includes(now.model);
  return [
    el("section", {},
      el("h2", {}, "Planner settings"),
      el("p", { class: "amnesic-note" },
        "What a search starts from. With no iterations given it runs for thirty seconds. The frontend keeps these in this browser, not in a session file. " +
        "Applying replaces everything saved by its Strategy Settings panel with this build's defaults for the two chosen here."),
      held ? "" : el("p", { class: "amnesic-warn" },
        `The saved settings name ${now.model ?? "no template set"}, which this build does not hold: a search would be refused.`),
      el("p", {},
        el("label", { for: "amnesic-start-set" }, "template set"), set,
        el("label", { for: "amnesic-start-iterations" }, "iterations"), iterations,
        el("button", {
          type: "button",
          onclick: () => {
            const count = iterations.value.trim() === "" ? null : Number(iterations.value);
            if (count !== null && (!Number.isInteger(count) || count < 1)) return say("iterations has to be a whole number, 1 or more, or empty for thirty seconds", true);
            defaults.start(localStorage, { model: set.value, iterations: count });
            reloadApp();
            say(`searches start from ${set.value} ${count === null ? "for thirty seconds" : `at ${count} iterations`}`);
          },
        }, "Apply"))),
  ];
};

// What this session was built from, as a link that builds it again, and the
// way back to the first screen. The link holds the template sets allowed in
// this session and what a search starts from now: configuration, and nothing
// that was asked or answered.
const world = ({ el, runtime, say }) => {
  const defaults = window.amnesicDefaults;
  const approved = init.profile();
  if (!approved) return [];
  const now = defaults?.starting(localStorage) ?? {};
  const sets = runtime.sets.list().filter((one) => one.allowed).map((one) => one.name);
  const current = {
    ...approved,
    sets,
    start: { set: sets.includes(now.model) ? now.model : sets[0] ?? null, iterations: now.model ? now.iterations : approved.start.iterations },
  };
  const address = init.link(current);
  const shown = el("input", { id: "amnesic-link", type: "text", readonly: "", value: address, size: "60", "aria-label": "a link to this configuration" });
  return [
    el("section", {},
      el("h2", {}, "This session's configuration"),
      el("p", { class: "amnesic-note" },
        `Template sets: ${sets.join(", ") || "none"}. A link to it carries the configuration and nothing that was asked or answered; ` +
        "whoever opens it is shown what it would fetch, and approves it or not."),
      el("p", {},
        el("button", { type: "button", id: "amnesic-copy-link", onclick: async () => {
          try {
            await navigator.clipboard.writeText(address);
            say("the link is copied");
          } catch {
            shown.select();
            say("select the link and copy it: this browser did not let the page do it", true);
          }
        } }, "Copy a link to this configuration"),
        el("button", { type: "button", id: "amnesic-choose-again", onclick: () => {
          init.forget();
          location.reload();
        } }, "Choose again"),
      ),
      el("p", {}, shown),
      el("p", { class: "amnesic-note" }, "Choosing again reloads the page at its first screen. The session is forgotten unless it was saved; what was fetched stays in this browser.")),
  ];
};

// The application's place is this page's fragment, as a path on this host;
// a fragment that carries a profile is read by the first screen and is not
// a place.
const start = location.hash.length > 1 && !location.hash.startsWith("#profile=") ? location.hash.slice(1) : site.pathname;

// Nothing is fetched until the first screen's visitor approves it
// (`init.mjs`): then the service worker, the runtime's code and the data,
// and only then the runtime. The frontend draws every structure through its
// service worker, so its frame is made after the worker is active, which
// the first screen has waited for by the time it lets Run be pressed.
let shell = null;
const init = startInit({
  root: document.body,
  site,
  base,
  files: window.amnesicFiles ?? null,
  defaults: window.amnesicDefaults ?? null,
  boot: (profile) => bootTab({ base, enabled: profile.sets, catalogues: profile.catalogues ?? null, precedents: profile.precedents ?? null, manifest: profile.manifest ?? null }),
  onRun: () => {
    shell?.show("askcos");
    shell?.point("amnesic", "← what was fetched, a link to it, and your session");
  },
});
const booted = init.tab;
// Set before the iframe is made, since the frontend's boot script looks for
// it as its page starts.
window.amnesicShell = { booted, base, init };
shell = startShell({
  root: document.body,
  app: { name: "askcos", src: start.startsWith(site.pathname) ? start : site.pathname, before: init.ran },
  tab: booted,
  capabilities,
  panels: (given) => [...world(given), ...planner(given)],
});
Object.assign(window.amnesicShell, shell);
