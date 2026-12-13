// The first screen: what this visit would build, shown before any of it is
// fetched, and fetched only once its visitor has approved it.
//
// A link carries a profile in its fragment (`amnesic/profile.mjs`); a bare
// visit gets the sets anybody may use. Either is shown as choices that can
// be changed: each template set with its size, the memory a page with it
// was measured at, its terms, and the hosts it would come from. Approving
// accepts the terms of what is ticked. Then everything approved is fetched,
// with progress a visitor can read: the application and the runtime's code
// into the browser's caches, the data into its store by hash. After that
// the page can answer with no host to ask, and Run opens the application.
//
// What was approved is remembered in this browser, so a second visit, or a
// second click on the same link, goes straight through. A link that asks
// for something else is shown again.
//
// `startInit(...)` returns at once:
//
//   tab        a promise for the runtime, there once everything is fetched
//   ran        a promise that settles when the application may be shown
//   profile()  what is on the screen, or what was approved
//   approve()  as the Approve button; the same promise as `tab`
//   run()      as the Run button
//   go()       both, for a driver
//   link()     this page's address with the approved profile in it
//   useFolder(files)   build from a folder saved from this page
//              (`amnesic/folder.mjs`) and not from any host's data
//   manifest() the manifest this visit is built from
import { makeData, readManifest } from "../../amnesic/data.mjs";
import { sha256 } from "../../amnesic/digest.mjs";
import { readFolder } from "../../amnesic/folder.mjs";
import { against, canonical, defaultProfile, filesOf, fromFragment, readProfile, toFragment } from "../../amnesic/profile.mjs";

const REMEMBERED = "amnesicProfile";
const CODE = "amnesic-code";
const HEAVY = 2e9;

const el = (tag, attributes = {}, ...children) => {
  const made = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (value === false || value === null || value === undefined) continue;
    if (name === "class") made.className = value;
    else if (name.startsWith("on")) made.addEventListener(name.slice(2), value);
    else made.setAttribute(name, value === true ? "" : value);
  }
  for (const child of children) made.append(child);
  return made;
};
const size = (bytes) =>
  bytes === undefined || bytes === null ? "" : bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : bytes >= 1e7 ? `${(bytes / 1e6).toFixed(0)} MB` : bytes >= 1e5 ? `${(bytes / 1e6).toFixed(1)} MB` : `${(bytes / 1e3).toFixed(1)} kB`;
const hostOf = (address) => {
  try {
    return new URL(address).host;
  } catch {
    return address;
  }
};

const STYLE = `
  .amnesic-init { position: fixed; inset: 0; z-index: 10; overflow: auto; background: #f6f7f9;
    font: 14px/1.45 system-ui, sans-serif; color: #1c1c1c; }
  .amnesic-init main { max-width: 900px; margin: 0 auto; padding: 28px 20px 60px; }
  .amnesic-init h1 { font-size: 20px; margin: 0 0 6px; }
  .amnesic-init h2 { font-size: 15px; margin: 22px 0 6px; }
  .amnesic-init p { margin: 6px 0; }
  .amnesic-init table { border-collapse: collapse; width: 100%; background: #fff; border: 1px solid #dfe3ea; border-radius: 6px; }
  .amnesic-init td, .amnesic-init th { text-align: left; padding: 6px 10px; border-bottom: 1px solid #eef0f3; vertical-align: top; font-size: 13px; }
  .amnesic-init th { font-weight: 600; color: #5a6270; }
  .amnesic-init button { font: inherit; padding: 6px 16px; margin: 0 8px 0 0; cursor: pointer; }
  .amnesic-init button.amnesic-go { background: #1f5fbf; color: #fff; border: 1px solid #1f5fbf; border-radius: 4px; }
  .amnesic-init button[disabled] { opacity: 0.5; cursor: default; }
  .amnesic-init select, .amnesic-init input[type=number] { font: inherit; padding: 3px 6px; margin-right: 14px; }
  .amnesic-init progress { width: 140px; vertical-align: middle; }
  .amnesic-init .amnesic-note { color: #5a6270; font-size: 13px; }
  .amnesic-init .amnesic-warn { color: #9a3b00; }
  .amnesic-init code { font: 12px ui-monospace, monospace; }
`;

export function startInit({ root, site, base, files = null, defaults = null, boot, onRun = () => {} }) {
  const hold = el("div", { class: "amnesic-init", role: "dialog", "aria-label": "what this page will fetch" });
  const body = el("main", {}, el("p", {}, "Reading what this page can fetch."));
  hold.append(el("style", {}, STYLE), body);
  root.append(hold);

  let resolveTab, rejectTab, resolveRan;
  const tab = new Promise((resolve, reject) => {
    resolveTab = resolve;
    rejectTab = reject;
  });
  tab.catch(() => {});
  const ran = new Promise((resolve) => {
    resolveRan = resolve;
  });

  // -- what the visit asks for ------------------------------------------------------
  let asked = null;
  let problem = null;
  try {
    asked = fromFragment(location.hash);
  } catch (error) {
    problem = `This link's configuration could not be read (${error.message}), so it is not used.`;
  }
  let remembered = null;
  try {
    remembered = localStorage.getItem(REMEMBERED) ? readProfile(localStorage.getItem(REMEMBERED)) : null;
  } catch {
    remembered = null;
  }
  // The address is the application's place again once the profile is read.
  if (asked) history.replaceState(null, "", location.pathname + location.search);

  let manifest = null;
  let profile = null;
  let dropped = [];
  let state = "choosing"; // choosing, fetching, fetched, failed, ran
  let failure = null;
  const progress = {}; // name -> { label, have, size, from, note }
  let approving = null;
  let made = null;
  // A folder saved from this page, chosen in place of the hosts' data.
  let folder = null;

  const sets = () =>
    Object.entries(manifest.datasets).filter(([, one]) => one.kind === "template_set").map(([name, one]) => ({ name, ...one }));
  const catalogues = () =>
    Object.entries(manifest.datasets).filter(([, one]) => one.kind === "catalogue").map(([name, one]) => ({ name, ...one }));
  const precedents = () =>
    Object.entries(manifest.datasets).filter(([, one]) => one.kind === "precedents").map(([name, one]) => ({ name, ...one }));
  const modules = () =>
    Object.entries(manifest.datasets).filter(([, one]) => one.kind === "module").map(([name, one]) => ({ name, ...one }));
  const chosenModules = () => profile.modules ?? [];
  const needed = () =>
    Object.entries(manifest.datasets)
      .filter(([, one]) => !["template_set", "catalogue", "precedents", "module"].includes(one.kind))
      .map(([name, one]) => ({ name, ...one }));
  const codeBytes = () => (files?.files ?? []).reduce((sum, one) => sum + one.size, 0);
  const total = () =>
    (files?.frontend ?? 0) + codeBytes() +
    needed().reduce((sum, one) => sum + (one.download ?? 0), 0) +
    catalogues().filter((one) => profile.catalogues.includes(one.name)).reduce((sum, one) => sum + (one.download ?? 0), 0) +
    precedents().filter((one) => profile.precedents.includes(one.name)).reduce((sum, one) => sum + (one.download ?? 0), 0) +
    modules().filter((one) => chosenModules().includes(one.name)).reduce((sum, one) => sum + (one.download ?? 0), 0) +
    sets().filter((one) => profile.sets.includes(one.name)).reduce((sum, one) => sum + (one.download ?? 0), 0);

  async function readManifestFor(wanted) {
    const at = wanted.manifest?.url ?? new URL("manifest.json", base).href;
    const response = await fetch(at, { cache: "no-cache" });
    if (!response.ok) throw new Error(`${at}: ${response.status}`);
    const text = await response.text();
    if (wanted.manifest && (await sha256(text)) !== wanted.manifest.sha256) {
      throw new Error(`${hostOf(at)} served another manifest than the one this link names`);
    }
    return readManifest(text, at);
  }

  // -- the screen -------------------------------------------------------------------
  const bar = (one) =>
    one.size
      ? el("span", {}, el("progress", { max: String(one.size), value: String(Math.min(one.have, one.size)) }), ` ${size(one.have)} of ${size(one.size)}`)
      : "";
  function render() {
    if (state === "ran") return;
    const choosing = state === "choosing";
    const hosts = folder ? `the folder${folder.name ? ` ${folder.name}` : ""}` : makeData({ manifest }).report().sources.join(", ") || "no host";
    const appHost = location.host;
    const line = (name, cells) => {
      const going = progress[name];
      return el("tr", {}, ...cells.map((cell) => el("td", {}, cell)),
        el("td", {}, going ? el("span", {}, bar(going), going.note ? el("div", { class: going.failed ? "amnesic-warn" : "amnesic-note" }, going.note) : "") : ""));
    };
    const device = navigator.deviceMemory;

    const setRows = sets().map((one) => {
      const ticked = profile.sets.includes(one.name);
      const heavy = (one.memory ?? 0) >= HEAVY;
      const box = el("input", {
        type: "checkbox", id: `amnesic-set-${one.name}`, checked: ticked, disabled: !choosing,
        onchange: () => {
          const next = box.checked ? [...profile.sets, one.name] : profile.sets.filter((name) => name !== one.name);
          profile = against({ ...profile, sets: next }, manifest).profile;
          render();
        },
      });
      return line(one.name, [
        box,
        el("label", { for: `amnesic-set-${one.name}` }, el("strong", {}, one.name), el("div", { class: "amnesic-note" }, "template set")),
        size(one.download),
        el("span", {}, size(one.memory),
          heavy ? el("div", { class: "amnesic-warn" }, device !== undefined && device < 8 ? `this device reports ${device} GB` : "more than a small laptop has") : ""),
        el("span", {}, one.licence ?? "", one.derived_from?.name ? el("div", { class: "amnesic-note" }, `from ${one.derived_from.name}`) : ""),
        hosts,
      ]);
    });
    // A catalogue of buyables, a vendor each where the manifest has them
    // so. A search stops at what can be bought, so with none ticked it
    // finds no route; that is allowed, and said.
    const catalogueRows = catalogues().map((one) => {
      const box = el("input", {
        type: "checkbox", id: `amnesic-catalogue-${one.name}`, checked: profile.catalogues.includes(one.name), disabled: !choosing,
        onchange: () => {
          const next = box.checked ? [...profile.catalogues, one.name] : profile.catalogues.filter((name) => name !== one.name);
          profile = against({ ...profile, catalogues: next }, manifest).profile;
          render();
        },
      });
      return line(one.name, [
        box,
        el("label", { for: `amnesic-catalogue-${one.name}` }, el("strong", {}, one.name),
          el("div", { class: "amnesic-note" }, one.source ? `buyables, shown as ${one.source}` : "buyables")),
        size(one.download), "",
        el("span", {}, one.licence ?? "", one.derived_from?.name ? el("div", { class: "amnesic-note" }, `from ${one.derived_from.name}`) : ""),
        hosts,
      ]);
    });
    // Precedent counts, a corpus each: how often a chemical is seen in the
    // reactions a template set came from. Shown beside a chemical, and kept
    // on every chemical of a search. Unticked, the count is zero.
    const precedentRows = precedents().map((one) => {
      const box = el("input", {
        type: "checkbox", id: `amnesic-precedents-${one.name}`, checked: profile.precedents.includes(one.name), disabled: !choosing,
        onchange: () => {
          const next = box.checked ? [...profile.precedents, one.name] : profile.precedents.filter((name) => name !== one.name);
          profile = against({ ...profile, precedents: next }, manifest).profile;
          render();
        },
      });
      return line(one.name, [
        box,
        el("label", { for: `amnesic-precedents-${one.name}` }, el("strong", {}, one.name),
          el("div", { class: "amnesic-note" }, `precedent counts, shown for ${one.named}; without them every count is 0`)),
        size(one.download), "",
        el("span", {}, one.licence ?? "", one.derived_from?.name ? el("div", { class: "amnesic-note" }, `from ${one.derived_from.name}`) : ""),
        hosts,
      ]);
    });
    // A module of upstream's that came with data of its own: what it adds,
    // in upstream's name for it. A search needs none of them, so none is
    // ticked unless a link asks; one left unticked is refused by name until
    // it is allowed in the amnesic view.
    const moduleRows = modules().map((one) => {
      const box = el("input", {
        type: "checkbox", id: `amnesic-module-${one.name}`, checked: chosenModules().includes(one.name), disabled: !choosing,
        onchange: () => {
          const next = box.checked ? [...chosenModules(), one.name] : chosenModules().filter((name) => name !== one.name);
          profile = against({ ...profile, modules: next }, manifest).profile;
          render();
        },
      });
      return line(one.name, [
        box,
        el("label", { for: `amnesic-module-${one.name}` }, el("strong", {}, one.name),
          el("div", { class: "amnesic-note" }, `${one.does ?? "a module"}; no search needs it, and without it what asks it is refused`)),
        size(one.download),
        el("span", {}, size(one.memory), one.memory ? el("div", { class: "amnesic-note" }, "its own, while loaded") : ""),
        el("span", {}, one.licence ?? "", one.derived_from?.name ? el("div", { class: "amnesic-note" }, `from ${one.derived_from.name}`) : ""),
        hosts,
      ]);
    });
    const neededRows = needed().map((one) =>
      line(one.name, [
        el("input", { type: "checkbox", checked: true, disabled: true, "aria-label": `${one.name}, always fetched` }),
        el("span", {}, el("strong", {}, one.name), el("div", { class: "amnesic-note" }, `${one.kind}, needed by every search`)),
        size(one.download), "",
        el("span", {}, one.licence ?? "", one.derived_from?.name ? el("div", { class: "amnesic-note" }, `from ${one.derived_from.name}`) : ""),
        hosts,
      ]));
    const codeRows = [
      line("application", [
        el("input", { type: "checkbox", checked: true, disabled: true, "aria-label": "the application, always fetched" }),
        el("span", {}, el("strong", {}, "the application"), el("div", { class: "amnesic-note" }, "ASKCOS's own frontend")),
        size(files?.frontend), "", "MIT", appHost,
      ]),
      line("runtime", [
        el("input", { type: "checkbox", checked: true, disabled: true, "aria-label": "the runtime, always fetched" }),
        el("span", {}, el("strong", {}, "the runtime"), el("div", { class: "amnesic-note" }, "what answers in place of a server: RDKit, ONNX Runtime, DuckDB, the planners")),
        size(codeBytes() || undefined), "", "", appHost,
      ]),
    ];

    const startSet = el("select", { id: "amnesic-init-set", disabled: !choosing,
      onchange: () => {
        profile = against({ ...profile, start: { ...profile.start, set: startSet.value } }, manifest).profile;
      } },
      ...profile.sets.map((name) => el("option", { value: name, selected: name === profile.start.set }, name)));
    const iterations = el("input", { id: "amnesic-init-iterations", type: "number", min: "1", max: "10000", disabled: !choosing,
      placeholder: "30 s", value: profile.start.iterations === null ? "" : String(profile.start.iterations),
      onchange: () => {
        const count = iterations.value.trim() === "" ? null : Number(iterations.value);
        if (count === null || (Number.isInteger(count) && count >= 1 && count <= 10000)) profile = { ...profile, start: { ...profile.start, iterations: count } };
      } });

    const actions =
      state === "choosing"
        ? el("p", {},
            el("button", { type: "button", class: "amnesic-go", id: "amnesic-approve", disabled: !profile.sets.length, onclick: () => approve() },
              `Approve and fetch ${size(total())}`),
            el("span", { class: "amnesic-note" }, profile.sets.length
              ? "Approving accepts the terms of everything ticked. What is already in this browser is not fetched again." +
                (catalogues().length && !profile.catalogues.length ? " With no buyables ticked nothing can be bought, so a search will find no route." : "")
              : "Tick at least one template set."))
        : state === "fetching"
          ? el("p", { class: "amnesic-note", role: "status" }, "Fetching. Each piece is checked against its hash before it is kept.")
          : state === "failed"
            ? el("p", {},
                el("span", { class: "amnesic-warn", role: "alert" }, `It could not all be fetched: ${failure} `),
                el("button", { type: "button", onclick: () => { state = "choosing"; approving = null; render(); } }, "Back"))
            : el("p", {},
                el("button", { type: "button", class: "amnesic-go", id: "amnesic-run", onclick: () => run() }, "Run"),
                el("span", { class: "amnesic-note" },
                  "Everything is in this browser. From here on the page asks no host for anything, and can be used unplugged. " +
                  "These choices, and a link to them, stay under “amnesic” at the top left."));

    body.replaceChildren(
      el("h1", {}, "ASKCOS, in this browser"),
      el("p", {},
        "This page plans syntheses without a server: the models and the data are fetched once, kept in this browser, and run here. " +
        "Nothing has been fetched yet. Below is what would be, where from, and on what terms."),
      folder
        ? el("p", { id: "amnesic-from-folder" },
            `What is listed is what the folder${folder.name ? ` ${folder.name}` : ""} holds, and what is ticked is what was enabled when it was saved. ` +
            "Its data is read from the folder, checked as a host's would be, and no host is asked for any. " +
            (folder.session ? "Its session is loaded with it. " : ""),
            choosing ? el("button", { type: "button", onclick: () => location.reload() }, "Not from a folder") : "")
        : asked
        ? el("p", {}, "The link you followed asks for what is ticked. Change it before approving if you like.")
        : el("p", {}, "With no link saying otherwise, what is ticked is the template set anybody may use, and the buyables ASKCOS's own hosted instance answers from."),
      problem ? el("p", { class: "amnesic-warn" }, problem) : "",
      folder?.incomplete.length ? el("p", { class: "amnesic-warn" }, `The folder lists and does not wholly hold: ${folder.incomplete.join(", ")}.`) : "",
      dropped.length ? el("p", { class: "amnesic-warn" }, `Asked for and not available here: ${dropped.join(", ")}.`) : "",
      asked?.manifest ? el("p", { class: "amnesic-note" }, `The data is described by ${asked.manifest.url}, which this link names by its hash.`) : "",
      el("h2", {}, "What is fetched"),
      el("table", {},
        el("tr", {}, ...["", "", "download", "memory, page and all", "terms", "from", ""].map((head) => el("th", {}, head))),
        ...setRows, ...catalogueRows, ...precedentRows, ...moduleRows, ...neededRows, ...codeRows),
      el("h2", {}, "What a search starts from"),
      el("p", {},
        el("label", { for: "amnesic-init-set" }, "template set "), startSet,
        el("label", { for: "amnesic-init-iterations" }, "iterations "), iterations),
      el("p", { class: "amnesic-note" },
        "Left empty, a search runs for thirty seconds, as it does at ASKCOS at MIT, and how far it gets depends on this machine. It is kept as the number of iterations it reached, so it can be replayed. Give a number to bound it by iterations instead, which is the same search on every machine."),
      actions,
      choosing && !folder && !made
        ? el("p", { class: "amnesic-note" },
            el("label", { for: "amnesic-folder" }, "Or build it from a folder saved from this page, with no host asked for data: "),
            picker)
        : "",
      el("p", { class: "amnesic-note" },
        el("a", { href: "privacy.html", target: "_blank" }, "What each host learns, and what stays here.")));
  }

  // -- a folder ---------------------------------------------------------------------
  // The folder's manifest and profile take the place of the page's and the
  // link's. Nothing is read of its chunks until it is approved.
  async function useFolder(files) {
    if (state !== "choosing" || made) throw new Error("the choice has been made: reload the page to choose a folder");
    const read = await readFolder(files);
    folder = read;
    manifest = read.manifest;
    asked = null;
    problem = null;
    ({ profile, dropped } = against(read.profile ?? defaultProfile(manifest), manifest));
    render();
  }
  // Made once: a drawing makes the screen anew, and the files are this
  // element's to hold.
  const picker = el("input", {
    type: "file", id: "amnesic-folder", webkitdirectory: true, multiple: true,
    onchange: () => {
      if (!picker.files.length) return;
      useFolder(picker.files).catch((error) => {
        problem = `That folder was not used: ${error.message}`;
        render();
      });
    },
  });

  // -- fetching ---------------------------------------------------------------------
  const step = (name, label, bytes) => (progress[name] = { label, have: 0, size: bytes ?? 0, note: "" });

  async function application() {
    const one = step("application", "the application", files?.frontend);
    if (!("serviceWorker" in navigator)) {
      one.note = "this browser has no service worker: the application is asked of its host as it is used, and structures are not drawn";
      return;
    }
    const ready = navigator.serviceWorker
      .register(new URL("sw.js", site), { scope: site.pathname })
      .then(() => navigator.serviceWorker.ready);
    // Not for ever: a browser that refuses the worker still gets the page.
    const settled = await Promise.race([ready.then(() => "ready"), new Promise((resolve) => setTimeout(() => resolve("late"), 180_000))]);
    if (settled === "late") {
      one.note = "the service worker did not start in three minutes; going on without it";
      return;
    }
    // A page that was open before the worker was is not yet its client.
    if (!navigator.serviceWorker.controller) {
      await Promise.race([
        new Promise((resolve) => navigator.serviceWorker.addEventListener("controllerchange", resolve, { once: true })),
        new Promise((resolve) => setTimeout(resolve, 5_000)),
      ]);
    }
    one.have = one.size;
    one.note = "kept";
  }

  async function code() {
    const one = step("runtime", "the runtime", codeBytes());
    if (!files || !globalThis.caches) {
      one.note = "not kept: it is asked of its host as it is used";
      return;
    }
    const cache = await caches.open(CODE);
    const waiting = [...files.files];
    const worker = async () => {
      while (waiting.length) {
        const file = waiting.shift();
        const address = new URL(file.path, site).href;
        if (!(await cache.match(address))) {
          const response = await fetch(address, { cache: "no-cache" });
          if (!response.ok) throw new Error(`${address}: ${response.status}`);
          // The shell's page is asked for as its directory.
          if (file.path === "amnesic/index.html") await cache.put(new URL("amnesic/", site).href, response.clone());
          await cache.put(address, response);
        }
        one.have += file.size;
      }
    };
    await Promise.all(Array.from({ length: 4 }, worker));
    // The list itself, which the shell's page reads before anything else:
    // with no host, the service worker answers it from here, and the page
    // knows what it holds.
    const listed = new URL("amnesic-files.json", site).href;
    await cache.put(listed, new Response(JSON.stringify(files), { headers: { "content-type": "application/json" } }));
    localStorage.setItem("amnesicCode", files.rev);
    one.note = "kept";
  }

  async function data(runtime) {
    const wanted = filesOf(profile, manifest);
    const names = [...new Set(wanted.map((one) => one.dataset))];
    for (const name of names) step(name, name, wanted.filter((one) => one.dataset === name).reduce((sum, one) => sum + one.size, 0));
    const watch = setInterval(async () => {
      const told = (await runtime.refresh()).data;
      for (const name of names) {
        const mine = wanted.filter((one) => one.dataset === name).map((one) => told.files[one.path]).filter(Boolean);
        progress[name].have = mine.reduce((sum, one) => sum + one.have, 0);
      }
      render();
    }, 400);
    try {
      for (const name of names) {
        const paths = wanted.filter((one) => one.dataset === name).map((one) => one.path);
        try {
          const told = await runtime.keep(paths);
          const all = Object.values(told);
          progress[name].have = progress[name].size;
          progress[name].note = all.some((one) => !one.kept)
            ? "not kept: this browser gives the page nowhere to keep it, so it is fetched when first needed"
            : all.every((one) => one.already) ? "already in this browser" : "fetched, checked and kept";
        } catch (error) {
          progress[name].failed = true;
          progress[name].note = String(error?.message ?? error);
          throw error;
        }
      }
    } finally {
      clearInterval(watch);
    }
  }

  function approve() {
    if (approving) return approving;
    state = "fetching";
    failure = null;
    for (const name of Object.keys(progress)) delete progress[name];
    render();
    const ticking = setInterval(render, 400);
    approving = (async () => {
      const first = canonical(profile) !== (remembered ? canonical(remembered) : null);
      await application();
      await code();
      render();
      made ??= await boot(profile, folder ? { text: folder.text, chunks: folder.chunks } : null);
      await data(made);
      // A folder's session is merged into the page's, as a loaded file is.
      if (folder?.session) made.session.load(await folder.session.text());
      localStorage.setItem(REMEMBERED, canonical(profile));
      // What a search starts from is the frontend's to keep; it is written
      // when a visitor chose it here, and left alone on a later visit.
      if (first && defaults && profile.start.set) {
        defaults.start(localStorage, {
          model: profile.start.set,
          iterations: profile.start.iterations,
          // One step asks for its reacting atoms, as upstream's does, where
          // the module that answers was chosen.
          atoms: (profile.modules ?? []).includes("atom_map_rxnmapper"),
        });
      }
      remembered = profile;
      state = "fetched";
      return made;
    })();
    approving.then(
      (runtime) => {
        clearInterval(ticking);
        render();
        resolveTab(runtime);
      },
      (error) => {
        clearInterval(ticking);
        state = "failed";
        failure = String(error?.message ?? error);
        approving = null;
        render();
      }
    );
    return approving;
  }

  function run() {
    if (state !== "fetched") throw new Error("nothing has been approved and fetched yet");
    state = "ran";
    hold.remove();
    resolveRan();
    onRun();
  }

  const started = (async () => {
    try {
      const wanted = asked ?? remembered;
      manifest = await readManifestFor(wanted ?? {});
      ({ profile, dropped } = against(wanted ?? defaultProfile(manifest), manifest));
    } catch (error) {
      // A link's manifest that cannot be had leaves the page its own.
      problem = `${problem ? `${problem} ` : ""}${error.message}. What this page itself offers is shown instead.`;
      manifest = await readManifestFor({});
      ({ profile, dropped } = against(defaultProfile(manifest), manifest));
      asked = null;
    }
    render();
    // The same as was approved here before: straight through.
    if (remembered && !dropped.length && !problem && canonical(profile) === canonical(remembered)) {
      await approve();
      run();
    }
  })();
  started.catch((error) => {
    body.replaceChildren(el("p", { class: "amnesic-warn", role: "alert" }, `This page could not start: ${error.message}`));
    rejectTab(error);
  });

  return {
    tab,
    ran,
    started,
    profile: () => profile,
    manifest: () => manifest,
    folder: () => (folder ? { name: folder.name, session: Boolean(folder.session), incomplete: folder.incomplete } : null),
    useFolder: async (files) => {
      await started;
      return useFolder(files);
    },
    state: () => ({ state, failure, progress: JSON.parse(JSON.stringify(progress)) }),
    choose(next) {
      if (state !== "choosing") throw new Error("the choice has been made");
      ({ profile, dropped } = against(readProfile(canonical(next)), manifest));
      render();
    },
    approve: async () => {
      await started;
      return approve();
    },
    run,
    async go(next = null) {
      await started;
      if (state === "ran") return tab;
      if (next && state === "choosing") this.choose(next);
      const runtime = await approve();
      if (state !== "ran") run();
      return runtime;
    },
    link: (of = profile) => `${location.origin}${location.pathname}${toFragment(of)}`,
    forget() {
      localStorage.removeItem(REMEMBERED);
    },
  };
}
