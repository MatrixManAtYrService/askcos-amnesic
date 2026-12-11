// Use the amnesic view as a person would, from inside the shell.
//
// Evaluated in the shell's page (`/amnesic/`) by `nix/browser/headless.mjs
// --inject`, and not part of what a visitor is served. One function,
// `__driveView()`, which goes through what the view is for, pressing the
// view's own buttons where it has them:
//
//   the guard      a heavy template set asked before it is allowed, the
//                  reason on the bar, the Datasets panel's button, asked again
//   the settings   the Planner settings panel's Apply, read back
//   the recording  Start, some questions, Stop, the file kept for the reader
//   a merge        a saved file loaded into a page with work of its own
//   a stale file   the same file, said to be made against another model
//   forgetting     by template set, then everything
(() => {
  const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
  const until = async (what, probe, ms = 120_000) => {
    const end = Date.now() + ms;
    for (;;) {
      let found = null;
      try {
        found = probe();
      } catch {
        // The view is between two drawings.
      }
      if (found) return found;
      if (Date.now() > end) throw new Error(`waited ${ms} ms for ${what}`);
      await sleep(200);
    }
  };
  const section = (title) =>
    [...document.querySelectorAll(".amnesic-panel section")].find((one) => one.querySelector("h2")?.textContent === title);
  const press = async (title, text) => {
    window.amnesicShell.show("amnesic");
    const button = await until(`the ${title} panel's ${text} button`, () =>
      [...(section(title)?.querySelectorAll("button") ?? [])].find((one) => one.textContent === text), 20_000);
    button.click();
    await sleep(500);
  };
  const bar = () => document.querySelector(".amnesic-status").textContent;
  const backend = (model) => [
    { retro_backend: "template_relevance", retro_model_name: model, max_num_templates: 100, max_cum_prob: 0.995 },
  ];

  window.__error = null;
  window.__viewReady = false;
  (async () => {
    // Not `ready` itself: it is a promise that waits for the approval below,
    // and a promise returned from `until` would be waited for.
    await until("the shell", () => Boolean(window.amnesicShell?.ready));
    // The first screen: approve what a bare visit offers, and run.
    await window.amnesicShell.init.go();
    window.__tab = await window.amnesicShell.ready;
    await until("the frontend in the askcos view", () => document.querySelector("iframe").contentWindow.document.querySelector("#app")?.__vue_app__);
    window.__viewReady = true;
  })().catch((error) => {
    window.__error = String(error?.stack ?? error);
  });

  window.__driveView = async () => {
    const tab = window.__tab;
    const oneStep = async (smiles, model) => {
      const answer = await tab.dispatch({
        method: "POST",
        url: "/api/tree-search/expand-one/call-sync",
        body: { smiles, retro_backend_options: backend(model), return_reacting_atoms: false },
      });
      return { status: answer.status, precursors: answer.body?.result?.length ?? null, detail: answer.body?.detail ?? null };
    };
    const rows = () => tab.session.rows();
    const keys = () => Object.fromEntries(tab.store.tables().map((table) => [table, tab.store.keys(table)]));
    const heavy = tab.sets.list().find((one) => one.heavy)?.name ?? null;
    const light = tab.sets.list().find((one) => !one.heavy).name;
    const out = { sets: tab.sets.list(), heavy, light };

    // -- the guard ------------------------------------------------------------------
    if (heavy) {
      const refused = await oneStep("CCO", heavy);
      await sleep(800);
      out.guard = { refused, loaded_then: (await tab.refresh()).loaded, bar_then: bar() };
      window.amnesicShell.show("amnesic");
      await until("the Datasets panel", () => section("Datasets"));
      await press("Datasets", [...section("Datasets").querySelectorAll("button")].find((one) => one.textContent.startsWith("Allow")).textContent);
      await until("the set to be allowed", () => tab.sets.list().find((one) => one.name === heavy).allowed, 30_000);
      const started = performance.now();
      out.guard.answered = await oneStep("CCO", heavy);
      out.guard.ms = Math.round(performance.now() - started);
      await sleep(800);
      out.guard.bar_after = bar();
      out.guard.datasets = Object.keys(tab.info.datasets ?? {});
    }

    // -- the planner's starting settings --------------------------------------------
    window.amnesicShell.show("amnesic");
    await until("the Planner settings panel", () => section("Planner settings"));
    out.settings = { seeded: window.amnesicDefaults.starting(localStorage) };
    document.querySelector("#amnesic-start-iterations").value = "7";
    await press("Planner settings", "Apply");
    await sleep(3000);
    out.settings.applied = window.amnesicDefaults.starting(document.querySelector("iframe").contentWindow.localStorage);
    document.querySelector("#amnesic-start-iterations").value = out.settings.seeded.iterations === null ? "" : String(out.settings.seeded.iterations);
    await press("Planner settings", "Apply");
    await sleep(3000);
    out.settings.restored = window.amnesicDefaults.starting(localStorage);

    // -- the debug recording --------------------------------------------------------
    const before = await oneStep("CCC", light); // not recorded
    await press("Debug recording", "Start recording");
    const recorded = [
      await oneStep("CC(=O)OCC", light),
      await oneStep("CC(=O)Nc1ccc(O)cc1", light),
      { status: (await tab.dispatch({ method: "POST", url: "/api/forward/controller/call-async", body: {} })).status },
    ];
    await press("Debug recording", "Stop recording");
    const after = await oneStep("CCCC", light); // not recorded
    const recording = tab.debug.save();
    const kept = await fetch("/keep/recording.json", { method: "POST", body: recording });
    if (!kept.ok) throw new Error(`the server did not keep the recording: ${kept.status}`);
    out.recording = { before, recorded, after, events: tab.debug.events(), bytes: recording.length };

    // -- a merge, and a stale file ----------------------------------------------------
    const file = tab.session.save();
    const inFile = keys();
    await press("Session", "Forget everything");
    const emptied = rows();
    await oneStep("OCCO", light); // work of this page's own, not in the file
    const own = keys();
    const told = window.amnesicShell.load(file);
    await sleep(1500);
    out.merge = { in_file: inFile, emptied, own, told, after: keys() };
    const other = JSON.parse(file);
    other.datasets[light] = { ...other.datasets[light], sha256: "0".repeat(64) };
    out.stale = { told: window.amnesicShell.load(JSON.stringify(other)), named: tab.session.stale() };
    await sleep(1500);

    // -- forgetting -------------------------------------------------------------------
    out.forget = { before: rows() };
    if (heavy) {
      out.forget.set = window.amnesicShell.clear({ set: heavy }, heavy);
      out.forget.after_set = rows();
    }
    out.forget.expansions = window.amnesicShell.clear({ table: "expansions" }, "expansions");
    out.forget.after_all = rows();
    out.forget.dangling = tab.store.keys("searches").length + tab.store.keys("results").length;

    out.loaded = (await tab.refresh()).loaded;
    out.boot = tab.info.timings;
    out.refused = tab.calls.filter((call) => call.detail).map((call) => `${call.method} ${call.path} ${call.status}`);
    out.user_agent = navigator.userAgent;
    return out;
  };
})();
