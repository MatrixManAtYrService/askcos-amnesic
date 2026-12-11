// The shell: a thin bar over an application, and a second view beside it.
//
// The application is somebody else's page, shown whole in an iframe so that
// nothing here can change how it looks. The second view is this project's:
// what the page remembers, and the choice of what to keep. Both are one
// document's, because what they share (loaded modules, a queue, a store)
// belongs to a document and a second browser tab would have its own cold
// copy of all of it.
//
//   startShell({ root, app, tab, capabilities })
//
//   root          an element to build in
//   app           { name, src, before, waiting }: the application's name on the bar,
//                 where its page is, and optionally a promise its page must
//                 not be loaded ahead of. Settled either way, the page loads.
//   tab           a promise for the runtime: `{ session, info, refresh, jobs,
//                 routes, missing, calls }`, and optionally `sets`:
//                 `{ list() -> [{ name, download, memory, heavy, allowed,
//                 loaded }], allow(name) -> promise }`, the datasets a user
//                 chooses among; `allow` rejects with why it cannot be
//   capabilities  optional, `() => [{ name, state, why }]`
//   panels        optional, `({ el, runtime, say, reloadApp }) => [element]`:
//                 sections of the application's own for the second view,
//                 made each time it is drawn
//
// This file imports nothing and knows nothing about what the application is.

const el = (tag, attributes = {}, ...children) => {
  const made = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (name === "class") made.className = value;
    else if (name.startsWith("on")) made.addEventListener(name.slice(2), value);
    else made.setAttribute(name, value);
  }
  for (const child of children) made.append(child);
  return made;
};

const megabytes = (bytes) => `${(bytes / 1e6).toFixed(bytes < 1e5 ? 3 : 1)} MB`;

export const STYLE = `
  html, body { margin: 0; height: 100%; }
  body { display: flex; flex-direction: column; font: 14px/1.4 system-ui, sans-serif; color: #1c1c1c; }
  .amnesic-bar { display: flex; align-items: center; gap: 4px; height: 30px; padding: 0 8px;
    background: #20242c; color: #d8dce4; flex: none; }
  .amnesic-bar button { all: unset; cursor: pointer; padding: 3px 12px; border-radius: 4px; }
  .amnesic-bar button[aria-pressed=true] { background: #3b4352; color: #fff; }
  .amnesic-bar button:focus-visible { outline: 2px solid #8ab4ff; }
  .amnesic-bar button.amnesic-pointed { outline: 2px solid #ffcf8a; animation: amnesic-point 1.2s ease-in-out 6; }
  .amnesic-bar .amnesic-pointer { color: #ffcf8a; font-size: 12px; margin-left: 6px; }
  @keyframes amnesic-point { 50% { outline-offset: 3px; background: #5a4a2a; } }
  .amnesic-bar .amnesic-status { margin-left: auto; font-size: 12px; opacity: 0.8;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
  .amnesic-bar .amnesic-status.amnesic-refused { opacity: 1; color: #ffcf8a; cursor: copy; user-select: all; }
  .amnesic-bar .amnesic-status.amnesic-refused:focus-visible { outline: 2px solid #8ab4ff; }
  .amnesic-view { flex: 1; min-height: 0; border: 0; width: 100%; }
  .amnesic-panel { overflow: auto; padding: 16px 24px; background: #f6f7f9; }
  .amnesic-panel section { background: #fff; border: 1px solid #dde1e7; border-radius: 6px;
    padding: 12px 16px; margin-bottom: 14px; max-width: 980px; }
  .amnesic-panel h2 { font-size: 15px; margin: 0 0 8px; }
  .amnesic-panel p { margin: 6px 0; }
  .amnesic-panel button { font: inherit; padding: 4px 12px; margin-right: 8px; cursor: pointer; }
  .amnesic-panel select, .amnesic-panel input[type=number] { font: inherit; padding: 3px 6px; margin-right: 12px; }
  .amnesic-panel label { margin-right: 4px; }
  .amnesic-panel table { border-collapse: collapse; width: 100%; font-size: 13px; }
  .amnesic-panel td, .amnesic-panel th { text-align: left; padding: 3px 10px 3px 0; border-bottom: 1px solid #eef0f3;
    vertical-align: top; }
  .amnesic-panel code { font: 12px ui-monospace, monospace; }
  .amnesic-note { color: #5a6270; font-size: 13px; }
  .amnesic-warn { color: #9a3b00; }
  [hidden] { display: none !important; }
`;

export function startShell({ root, app, tab, capabilities = null, panels = null }) {
  const frame = el("iframe", { class: "amnesic-view", title: app.name });
  // What `before` waits for can be a first visit's whole download, so the
  // frame says so and is not left white.
  if (app.before && app.waiting) {
    frame.srcdoc = `<body style="font: 15px system-ui, sans-serif; color: #5a6270; padding: 40px">${app.waiting}</body>`;
  }
  Promise.resolve(app.before)
    .catch(() => {})
    .then(() => {
      frame.removeAttribute("srcdoc");
      frame.src = app.src;
    });
  const panel = el("div", { class: "amnesic-view amnesic-panel", hidden: "" });
  const status = el("span", { class: "amnesic-status" }, "starting");
  const views = { [app.name]: frame, amnesic: panel };
  const buttons = {};
  const show = (name) => {
    for (const [one, view] of Object.entries(views)) {
      view.hidden = one !== name;
      buttons[one].setAttribute("aria-pressed", String(one === name));
    }
    if (name === "amnesic") render();
  };
  const bar = el("div", { class: "amnesic-bar", role: "toolbar", "aria-label": "views" });
  for (const name of Object.keys(views)) {
    buttons[name] = el("button", { type: "button", "aria-pressed": "false", onclick: () => show(name) }, name);
    bar.append(buttons[name]);
  }
  bar.append(status);
  root.append(el("style", {}, STYLE), bar, frame, panel);

  // -- the application's place, kept in this page's address ------------------------
  // The application moves between its pages inside the iframe, and a reload
  // of this page would otherwise start it from its front page.
  const place = () => {
    try {
      const at = frame.contentWindow.location;
      return at.pathname + at.search + at.hash;
    } catch {
      return null;
    }
  };
  setInterval(() => {
    const at = place();
    if (at?.startsWith("/") && `#${at}` !== location.hash) history.replaceState(null, "", `#${at}`);
  }, 500);

  // -- what was refused, said on the bar -------------------------------------------
  // The application is told why a request was refused and may not pass it
  // on: upstream's frontend shows a refused expansion as "No precursor
  // found". So the reason is said here, over whichever view is open, until
  // a later request of the same path is answered.
  let seen = 0;
  let refusal = null;
  // A task is asked about by its id, so no later request is "of the same
  // path" as one that failed: every task's path is taken as one.
  const subject = (path) => path.replace(/^(\/api\/legacy\/celery\/task)\/.*$/, "$1");
  // What a click on the bar's words copies: the request and why it was not
  // answered, or why the runtime did not start. Null when there is nothing
  // to report.
  let report = null;
  let copied = 0;
  const complain = (words, whole) => {
    report = whole;
    if (Date.now() - copied > 1500) status.textContent = words;
    status.title = whole ? `${whole}\n(click to copy)` : "";
    status.classList.toggle("amnesic-refused", Boolean(whole));
    if (whole) {
      status.setAttribute("role", "button");
      status.setAttribute("tabindex", "0");
    } else {
      status.removeAttribute("role");
      status.removeAttribute("tabindex");
    }
  };
  let failed = null;
  setInterval(() => {
    if (failed) return complain(failed, failed);
    if (!runtime?.calls) return;
    for (const call of runtime.calls.slice(seen)) {
      if (call.detail) refusal = call;
      else if (refusal && subject(call.path) === subject(refusal.path) && call.status < 400) refusal = null;
    }
    seen = runtime.calls.length;
    // The request is named once: a path nothing answers is already in its
    // own refusal.
    if (refusal) {
      complain(`refused: ${refusal.detail}`,
        refusal.detail.includes(refusal.path) ? refusal.detail : `${refusal.method} ${refusal.path}: ${refusal.detail}`);
    }
    else complain("ready", null);
  }, 500);
  // The words are an error somebody will want to send on, so a click copies
  // them whole (the bar cuts them short). Where the browser does not let a
  // page write the clipboard they are selected, to be copied by hand.
  const copy = async () => {
    if (!report) return;
    try {
      await navigator.clipboard.writeText(report);
      copied = Date.now();
      status.textContent = "copied";
    } catch {
      const range = document.createRange();
      range.selectNodeContents(status);
      const selection = getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
    }
  };
  status.addEventListener("click", copy);
  status.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      copy();
    }
  });

  // -- the amnesic view -------------------------------------------------------------
  let runtime = null;
  let said = "";
  const say = (text, warn = false) => {
    said = { text, warn };
    render();
  };

  // A session is saved gzipped: it is JSON that repeats itself (one search's
  // was 33 MB and 1.7 MB gzipped), and it is a file people send each other.
  // A browser without `CompressionStream` saves it plain; loading reads
  // either, told apart by gzip's first two bytes.
  const gzipped = async (text) =>
    new Response(new Blob([text]).stream().pipeThrough(new CompressionStream("gzip"))).blob();
  async function textOf(file) {
    const head = new Uint8Array(await file.slice(0, 2).arrayBuffer());
    if (head[0] !== 0x1f || head[1] !== 0x8b) return file.text();
    try {
      return await new Response(file.stream().pipeThrough(new DecompressionStream("gzip"))).text();
    } catch {
      throw new Error("the file is gzip and does not decompress");
    }
  }

  async function save() {
    const text = runtime.session.save();
    const stamp = new Date().toISOString().replace(/[:.]/g, "-");
    if (typeof CompressionStream === "undefined") {
      download(text, `session-${stamp}.amnesic.json`);
      say(`saved ${megabytes(text.length)}`);
      return { bytes: text.length, gzip: false };
    }
    const blob = await gzipped(text);
    const link = el("a", { href: URL.createObjectURL(blob), download: `session-${stamp}.amnesic.json.gz` });
    link.click();
    URL.revokeObjectURL(link.href);
    say(`saved ${megabytes(blob.size)} (${megabytes(text.length)} before gzip)`);
    return { bytes: blob.size, plain: text.length, gzip: true };
  }

  function download(text, name) {
    const link = el("a", { href: URL.createObjectURL(new Blob([text], { type: "application/json" })), download: name });
    link.click();
    URL.revokeObjectURL(link.href);
  }

  function saveRecording() {
    const text = runtime.debug.save();
    if (text === null) return say("nothing was recorded", true);
    download(text, `recording-${new Date().toISOString().replace(/[:.]/g, "-")}.amnesic-debug.json`);
    say(`saved a recording of ${megabytes(text.length)}`);
  }

  function load(text) {
    try {
      const { operations, applied, stale } = runtime.session.load(text);
      const about = stale === null
        ? "whether it was made against this page's datasets is not known until they load"
        : stale.length
          ? `made against other content of: ${stale.join(", ")}`
          : "made against this page's datasets";
      say(`loaded ${operations} operation(s), ${applied} new here; ${about}`, Boolean(stale?.length));
      // The application read its lists before the file arrived.
      frame.contentWindow.location.reload();
      return { operations, applied, stale };
    } catch (error) {
      say(`not loaded: ${error.message}`, true);
      throw error;
    }
  }

  // Forget a part of what the page holds. The application read its lists
  // before this, so it is reloaded as after a load.
  function clear(what, name) {
    const cleared = runtime.session.clear(what);
    const count = Object.values(cleared).reduce((sum, n) => sum + n, 0);
    say(count ? `forgot ${Object.entries(cleared).map(([table, n]) => `${n} of ${table}`).join(", ")} (${name})` : `nothing to forget (${name})`);
    if (count) frame.contentWindow.location.reload();
    return cleared;
  }

  const picker = el("input", {
    type: "file",
    accept: ".json,.gz,application/json,application/gzip",
    hidden: "",
    onchange: async () => {
      const [file] = picker.files;
      if (file) {
        try {
          load(await textOf(file));
        } catch (error) {
          say(`not loaded: ${error.message}`, true);
        }
      }
      picker.value = "";
    },
  });

  const row = (...cells) => el("tr", {}, ...cells.map((cell) => el("td", {}, cell)));
  const code = (text) => el("code", {}, text);

  async function render() {
    if (panel.hidden) return;
    if (!runtime) {
      panel.replaceChildren(el("section", {}, el("p", {}, "The runtime is starting.")));
      return;
    }
    const info = await runtime.refresh();
    const rows = runtime.session.rows();
    const stale = runtime.session.stale();

    const session = el("section", {},
      el("h2", {}, "Session"),
      el("p", { class: "amnesic-note" },
        "Everything this page has been asked and what it answered, as one file. " +
        "Closing or reloading the page forgets all of it unless it is saved here."),
      el("p", {},
        el("button", { type: "button", onclick: save }, "Save session"),
        el("button", { type: "button", onclick: () => picker.click() }, "Load session"),
        picker),
      said ? el("p", { class: said.warn ? "amnesic-warn" : "amnesic-note", role: "status" }, said.text) : "",
      el("table", {}, ...Object.entries(rows).filter(([, count]) => count).map(([table, count]) =>
        row(table, String(count),
          el("button", { type: "button", onclick: () => clear({ table }, table) }, `Forget ${table}`)))),
      Object.values(rows).some((count) => count)
        ? el("p", {}, el("button", { type: "button", onclick: () => clear({}, "everything") }, "Forget everything"))
        : el("p", { class: "amnesic-note" }, "Nothing yet."),
      stale?.length ? el("p", { class: "amnesic-warn" }, `A loaded file was made against other content of: ${stale.join(", ")}.`) : "");

    const loaded = el("section", {},
      el("h2", {}, "Loaded"),
      el("p", { class: "amnesic-note" },
        "What this page has fetched and started. A saved session is shown with the first of these alone; " +
        "the rest load when something new is asked."),
      el("table", {},
        row("parts", info.loaded.join(", ") || "none"),
        ...Object.entries(info.timings).map(([name, ms]) => row(name, `${ms} ms`)),
        ...Object.entries(info.versions ?? {}).map(([name, version]) => row(name, String(version))),
        ...Object.entries(info.datasets ?? {}).map(([name, one]) => row(`dataset ${name}`, code(one.sha256.slice(0, 16))))));

    // Where the data came from. It arrives in pieces named by their hash,
    // from whichever host has them, and a piece is used only if it hashes
    // to its name; what was fetched is kept in this browser and not asked
    // for again (`data.mjs`).
    const fetched = (data) => {
      if (!data) return [];
      const hosts = Object.entries(data.byHost);
      const lines = [
        el("p", { class: "amnesic-note" },
          `Data is asked of ${data.sources.join(", ") || "no host"}, in pieces checked against their hash. ` +
          (hosts.length
            ? `This page fetched ${hosts.map(([host, bytes]) => `${megabytes(bytes)} from ${host}`).join(" and ")}`
            : "This page has fetched nothing") +
          (data.fromStore ? `, and took ${megabytes(data.fromStoreBytes)} from what this browser kept from an earlier visit.` : ".") +
          (data.store ? "" : " This browser gives the page nowhere to keep it, so a reload fetches it again.")),
      ];
      const refused = [...new Set(data.refused.map((one) => `${one.host} ${one.why}, for piece ${one.chunk + 1} of ${one.path}`))];
      if (refused.length) {
        lines.push(el("p", { class: "amnesic-warn" }, `Refused: ${refused.slice(0, 5).join("; ")}${refused.length > 5 ? `; and ${refused.length - 5} more` : ""}.`));
      }
      if (data.storeFailed) lines.push(el("p", { class: "amnesic-warn" }, `Keeping it failed: ${data.storeFailed}.`));
      return lines;
    };

    // The datasets there are to ask, what each costs, and the heavy ones'
    // permission. `deviceMemory` is Chromium's, in GB and never above 8.
    const device = navigator.deviceMemory;
    const small = device === undefined || device < 8;
    const cost = (bytes) => (bytes === undefined ? "" : bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : megabytes(bytes));
    const choices = runtime.sets
      ? el("section", {},
          el("h2", {}, "Datasets"),
          el("p", { class: "amnesic-note" },
            "What was approved when the page started is in this browser, and loads when something first asks it. " +
            "A set that was not approved is refused until it is allowed here, which accepts its terms; it is then " +
            "fetched when first asked, and the page forgets the permission when it is reloaded."),
          el("table", {},
            el("tr", {}, el("th", {}, "template set"), el("th", {}, "terms"), el("th", {}, "download"), el("th", {}, "memory, page and all"), el("th", {}, ""), el("th", {}, "")),
            ...runtime.sets.list().map((one) =>
              row(one.name, one.licence ?? "", cost(one.download), cost(one.memory),
                el("button", { type: "button", onclick: () => clear({ set: one.name }, one.name) }, "Forget its answers"),
                one.loaded ? "loaded" : one.allowed ? (one.heavy ? "allowed" : "") : el("button", {
                  type: "button",
                  onclick: async () => {
                    try {
                      await runtime.sets.allow(one.name);
                      say(`${one.name} is allowed`);
                    } catch (error) {
                      say(`not allowed: ${error.message}`, true);
                    }
                  },
                }, small ? `Allow ${one.name} anyway` : `Allow ${one.name}`)))),
          runtime.parts?.list().length
            ? el("table", {},
                el("tr", {}, el("th", {}, "module"), el("th", {}, "terms"), el("th", {}, "download"), el("th", {}, "memory, its own"), el("th", {}, "")),
                ...runtime.parts.list().map((one) =>
                  row(one.name, one.licence ?? "", cost(one.download), cost(one.memory),
                    one.loaded
                      ? el("button", {
                          type: "button",
                          onclick: async () => {
                            await runtime.parts.stop(one.name);
                            say(`${one.name} is unloaded: its worker is ended and its memory given back; it loads again when next asked`);
                          },
                        }, `Unload ${one.name}`)
                      : one.allowed ? "allowed; loads when first asked" : el("button", {
                          type: "button",
                          onclick: () => {
                            try {
                              runtime.parts.allow(one.name);
                              say(`${one.name} is allowed`);
                            } catch (error) {
                              say(`not allowed: ${error.message}`, true);
                            }
                          },
                        }, `Allow ${one.name}`))))
            : "",
          runtime.parts?.list().length
            ? el("p", { class: "amnesic-note" },
                "A module has a worker of its own, started when it is first asked. Unloading ends that worker, which is the only way a page gets its memory back.")
            : "",
          ...fetched(info.data),
          runtime.sets.list().some((one) => one.heavy && !one.allowed) && small
            ? el("p", { class: "amnesic-warn" },
                device === undefined
                  ? "This browser does not say how much memory the device has. A phone or a small laptop will run out."
                  : `This device reports ${device} GB of memory, which is not enough.`)
            : "")
      : "";

    const recorded = el("section", {},
      el("h2", {}, "Recording"),
      el("p", { class: "amnesic-note" },
        "Each row is a question and the recording of everything that was said in answering it. " +
        "A row replays to its answer with no model loaded."),
      el("table", {},
        el("tr", {}, el("th", {}, "table"), el("th", {}, "key"), el("th", {}, "about"), el("th", {}, "answer")),
        ...runtime.store.tables().flatMap((table) =>
          runtime.store.keys(table).slice(0, 200).map((key) => {
            const held = runtime.store.get(table, key);
            const about = held.request?.target ?? held.request?.smiles ?? held.target_smiles ?? "";
            return row(table, code(key.slice(0, 12)), about, held.answer_sha256 ? code(held.answer_sha256.slice(0, 12)) : (held.result_state ?? ""));
          }))));

    // The debug recording: everything asked and answered while it is on.
    const debug = runtime.debug;
    const kept = debug
      ? el("section", {},
          el("h2", {}, "Debug recording"),
          el("p", { class: "amnesic-note" },
            "Off unless started here. While on, every request and every answer between the parts of the page is kept in memory, " +
            "refusals and failures included, to be saved as a file for someone to look at. It holds everything typed."),
          el("p", {},
            debug.recording()
              ? el("button", { type: "button", onclick: () => { debug.stop(); render(); } }, "Stop recording")
              : el("button", { type: "button", onclick: () => { debug.start(); render(); } },
                  debug.events() ? "Start a new recording" : "Start recording"),
            debug.events()
              ? el("button", { type: "button", onclick: saveRecording }, "Save recording")
              : "",
            debug.recording() ? `recording: ${debug.events()} event(s)` : debug.events() ? `stopped: ${debug.events()} event(s)` : "off"))
      : "";

    const jobs = runtime.jobs.list();
    const queue = el("section", {},
      el("h2", {}, "Work"),
      jobs.length
        ? el("table", {}, ...jobs.slice(-50).reverse().map((job) =>
            row(job.kind, job.state, job.finished ? `${job.finished - job.started} ms` : "")))
        : el("p", { class: "amnesic-note" }, "Nothing has been asked for yet."));

    const able = el("section", {},
      el("h2", {}, "What this build answers"),
      el("p", { class: "amnesic-note" },
        `${runtime.routes.length} paths are answered. A path that is not is refused by name, and listed here once it has been asked for.`),
      capabilities ? el("table", {}, ...capabilities().map((one) => row(one.name, one.state, one.why ?? ""))) : "",
      runtime.missing.length
        ? el("table", {}, el("tr", {}, el("th", {}, "asked for and not in this build")),
            ...[...new Set(runtime.missing.map((call) => `${call.method} ${call.path}`))].map((line) => row(code(line))))
        : el("p", { class: "amnesic-note" }, "Nothing has been asked for that is not here."),
      runtime.calls.some((call) => call.detail)
        ? el("table", {}, el("tr", {}, el("th", {}, "refused"), el("th", {}, "why")),
            ...[...new Map(runtime.calls.filter((call) => call.detail)
              .map((call) => [`${call.path} ${call.detail}`, call])).values()].slice(-20).reverse()
              .map((call) => row(code(`${call.method} ${call.path}`), call.detail)))
        : "");

    const own = panels
      ? panels({ el, runtime, say, reloadApp: () => frame.contentWindow.location.reload() })
      : [];
    panel.replaceChildren(session, choices, ...own, kept, loaded, recorded, queue, able);
  }

  const ready = Promise.resolve(tab).then((made) => {
    runtime = made;
    status.textContent = "ready";
    render();
    return made;
  });
  ready.catch((error) => {
    failed = `the runtime did not start: ${error.message}`;
    complain(failed, failed);
  });
  show(app.name);

  // Point at a view's button for a while, with a few words: the way back
  // to something a visitor has just left.
  function point(name, words, ms = 12_000) {
    const said = el("span", { class: "amnesic-pointer", role: "status" }, words);
    buttons[name].classList.add("amnesic-pointed");
    buttons[name].after(said);
    const done = () => {
      buttons[name].classList.remove("amnesic-pointed");
      said.remove();
    };
    setTimeout(done, ms);
    buttons[name].addEventListener("click", done, { once: true });
  }

  return { ready, show, save, load, loadFile: async (file) => load(await textOf(file)), gzipped, clear, place, point };
}
