// Save a session in one browser and load it in another, from inside the shell.
//
// Evaluated in the shell's page (`/amnesic/`) by `nix/browser/headless.mjs
// --inject`, and not part of what a visitor is served. Two functions, for two
// runs of the driver with a browser thrown away between them, which is what
// "close the tab" means to a machine:
//
//   __driveSave()   search from upstream's Tree Builder in the askcos view,
//                   then save the session as the amnesic view's button does,
//                   and hand the file to the driver's server
//   __driveLoad()   in a fresh browser: load that file as the amnesic view
//                   does, open the result in the Tree Explorer, and say what
//                   was shown and which parts of the runtime it took
(() => {
  const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
  const until = async (what, probe, ms = 120_000) => {
    const end = Date.now() + ms;
    for (;;) {
      let found = null;
      try {
        found = probe();
      } catch {
        // The iframe is between two documents.
      }
      if (found) return found;
      if (Date.now() > end) throw new Error(`waited ${ms} ms for ${what}`);
      await sleep(200);
    }
  };
  const frame = () => document.querySelector("iframe").contentWindow;
  const visible = (selector) =>
    [...frame().document.querySelectorAll(selector)].filter((one) => one.offsetParent !== null);
  const button = (text) => visible("button").find((one) => one.textContent.trim().toLowerCase() === text);
  const dismiss = async () => {
    for (let i = 0; i < 5 && button("ok"); i += 1) {
      button("ok").click();
      await sleep(400);
    }
  };
  const SHOWN = /Discovered \d+ trees? after exploring \d+ total chemicals and \d+ total reactions/;
  const explore = async (tab, id) => {
    const before = tab.calls.length;
    frame().location.href = `/network?tab=TE&id=${id}`;
    const shown = await until("the Tree Explorer to show the result", () => SHOWN.exec(frame().document.body.innerText)?.[0], 300_000);
    const draws = () =>
      tab.calls.slice(before).filter((call) => call.path.startsWith("/api/draw") && call.status === 200).length;
    try {
      await until("the Tree Explorer to draw a structure", () => draws() > 0, 120_000);
      await sleep(3000);
    } catch {
      // Counted as none drawn.
    }
    return { shown, drawn: draws() };
  };
  const summary = async (tab) => ({
    loaded: (await tab.refresh()).loaded,
    boot: tab.info.timings,
    rows: tab.session.rows(),
    refused: tab.calls.filter((call) => call.status !== 200).map((call) => `${call.method} ${call.path} ${call.status}`),
    user_agent: navigator.userAgent,
  });

  window.__error = null;
  window.__shellReady = false;
  (async () => {
    // Injected scripts run before the page's own module, which is what sets
    // `amnesicShell`, and `ready` is added to it once the shell is laid out.
    // Not `ready` itself: it is a promise that waits for the approval below,
    // and a promise returned from `until` would be waited for.
    await until("the shell", () => Boolean(window.amnesicShell?.ready));
    // The first screen: approve what a bare visit offers, and run.
    await window.amnesicShell.init.go();
    window.__tab = await window.amnesicShell.ready;
    await until("the frontend in the askcos view", () => frame().document.querySelector("#app")?.__vue_app__);
    console.log(`booted: ${JSON.stringify(window.__tab.info.timings)}`);
    window.__shellReady = true;
  })().catch((error) => {
    window.__error = String(error?.stack ?? error);
  });

  window.__driveSave = async () => {
    const tab = window.__tab;
    const override = await fetch("/drive-target.txt");
    const target = override.ok ? (await override.text()).trim() : "CCOC(C)=O";

    frame().location.href = "/network?tab=IPP";
    await until("the Tree Builder's button", () => frame().document.querySelector("[data-cy=ipp-build-tree]"));
    await dismiss();
    const box = await until("the target box", () => visible("input[placeholder=SMILES]")[0]);
    Object.getOwnPropertyDescriptor(frame().HTMLInputElement.prototype, "value").set.call(box, target);
    box.dispatchEvent(new (frame().Event)("input", { bubbles: true }));
    await sleep(300);
    const loadedBefore = (await tab.refresh()).loaded;
    const started = performance.now();
    frame().document.querySelector("[data-cy=ipp-build-tree]").click();
    await until("the job to be submitted", () => tab.jobs.list().length > 0, 60_000);
    await dismiss();
    await tab.jobs.idle();
    const ms = Math.round(performance.now() - started);
    const result = (await tab.dispatch({ url: "/api/results/list" })).body[0];
    const seen = result?.result_state === "completed" ? await explore(tab, result.result_id) : { shown: null, drawn: 0 };

    // What the amnesic view's Save button writes.
    const text = tab.session.save();
    const kept = await fetch("/keep/session.json", { method: "POST", body: text });
    if (!kept.ok) throw new Error(`the server did not keep the session: ${kept.status}`);
    const { digestOf, rowsOf } = await import(new URL("web/runtime/gateway.mjs", window.amnesicShell.base).href);
    return {
      searches: [{ target, result_id: result?.result_id ?? null, result_state: result?.result_state ?? null, trees: result?.num_trees ?? null, ms, ...seen }],
      loaded_before_the_search: loadedBefore,
      digest: await digestOf(rowsOf(tab.store)),
      session_bytes: text.length,
      ...(await summary(tab)),
    };
  };

  window.__driveLoad = async () => {
    const tab = window.__tab;
    const file = await fetch("/session.json");
    if (!file.ok) throw new Error(`no session file to load: ${file.status}`);
    const text = await file.text();
    const before = tab.session.rows();
    const started = performance.now();
    // What the amnesic view's Load button does with a chosen file.
    const told = window.amnesicShell.load(text);
    const result = (await tab.dispatch({ url: "/api/results/list" })).body[0];
    const seen = result?.result_state === "completed" ? await explore(tab, result.result_id) : { shown: null, drawn: 0 };
    const ms = Math.round(performance.now() - started);
    const { digestOf, rowsOf } = await import(new URL("web/runtime/gateway.mjs", window.amnesicShell.base).href);
    return {
      searches: [{ target: result?.target_smiles ?? null, result_id: result?.result_id ?? null, result_state: result?.result_state ?? null, trees: result?.num_trees ?? null, ms, ...seen }],
      rows_before_the_load: before,
      told,
      digest: await digestOf(rowsOf(tab.store)),
      session_bytes: text.length,
      ...(await summary(tab)),
    };
  };
})();
