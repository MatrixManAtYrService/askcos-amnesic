// Use upstream's frontend as a person would, from inside the page.
//
// Evaluated in the site's page by `nix/browser/headless.mjs --inject`. It is
// not part of what a visitor is served: the site has no test hook, and this
// reaches the frontend only through what is on the screen (upstream's own
// `data-cy` handles, which its Cypress tests use) and through the address
// bar's router.
//
// `window.__driveTreeBuilder()` types a target into the planner, presses One
// Step and waits for the precursors, presses Build Tree and waits for the
// job, opens the result in the Tree Explorer and says what the page showed. It also asks for one path this build does
// not have, the way the frontend would.
(() => {
  const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
  const until = async (what, probe, ms = 120_000) => {
    const end = Date.now() + ms;
    for (;;) {
      const found = probe();
      if (found) return found;
      if (Date.now() > end) throw new Error(`waited ${ms} ms for ${what}`);
      await sleep(200);
    }
  };
  const visible = (selector) => [...document.querySelectorAll(selector)].filter((one) => one.offsetParent !== null);
  const button = (text) => visible("button").find((one) => one.textContent.trim().toLowerCase() === text);
  const router = () => document.querySelector("#app").__vue_app__.config.globalProperties.$router;
  // A dialog covers the page until it is answered: the guest notice, and the
  // "job submitted" notice.
  const dismiss = async () => {
    for (let i = 0; i < 5 && button("ok"); i += 1) {
      button("ok").click();
      await sleep(400);
    }
  };

  window.__error = null;
  window.__siteReady = false;
  (async () => {
    const tab = await window.amnesic.booted;
    await until("the Tree Builder's button", () => document.querySelector("[data-cy=ipp-build-tree]"));
    window.__tab = tab;
    console.log(`booted: ${JSON.stringify(tab.info.timings)}`);
    window.__siteReady = true;
  })().catch((error) => {
    window.__error = String(error?.stack ?? error);
  });

  window.__driveTreeBuilder = async () => {
    const tab = window.__tab;
    const override = await fetch("/drive-target.txt");
    const target = override.ok && !(override.headers.get("content-type") ?? "").includes("html")
      ? (await override.text()).trim()
      : "CCOC(C)=O";

    await dismiss();
    const box = await until("the target box", () => visible("input[placeholder=SMILES]")[0]);
    // Vue reads the box on an `input` event, and a value set by script does
    // not send one.
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(box, target);
    box.dispatchEvent(new Event("input", { bubbles: true }));
    await sleep(300);

    // One Step first: the Interactive Path Planner expands the target and
    // puts its precursors on the canvas, each a structure drawn by URL.
    const drawnBefore = tab.calls.filter((call) => call.path.startsWith("/api/draw")).length;
    const stepStarted = performance.now();
    document.querySelector("[data-cy=ipp-one-step]").click();
    const stepJob = await until(
      "the expansion to finish",
      () => tab.jobs.list().find((job) => job.kind === "tree-search/expand-one" && job.finished),
      30 * 60_000
    );
    const stepMs = Math.round(performance.now() - stepStarted);
    await sleep(3000);
    await dismiss();
    const step = {
      job: stepJob.state,
      error: stepJob.error ?? null,
      precursors: stepJob.value?.response?.result?.length ?? null,
      drawn: tab.calls.filter((call) => call.path.startsWith("/api/draw") && call.status === 200).length - drawnBefore,
      ms: stepMs,
    };

    const jobsBefore = tab.jobs.list().length;
    const started = performance.now();
    document.querySelector("[data-cy=ipp-build-tree]").click();
    await until("the job to be submitted", () => tab.jobs.list().length > jobsBefore, 60_000);
    await dismiss();
    await tab.jobs.idle();
    const searchMs = Math.round(performance.now() - started);
    const job = tab.jobs.list().at(-1);

    const listed = (await tab.dispatch({ url: "/api/results/list" })).body;
    const result = listed[0];
    let shown = null;
    let drawn = 0;
    if (result?.result_state === "completed") {
      const before = tab.calls.length;
      await router().push(`/network?tab=TE&id=${result.result_id}`);
      shown = await until(
        "the Tree Explorer to show the result",
        () => /Discovered \d+ trees? after exploring \d+ total chemicals and \d+ total reactions/.exec(document.body.innerText)?.[0],
        180_000
      );
      // The structures arrive after the text, each as an image the browser
      // asks `/api/draw/` for. How long after depends on the machine and on
      // how many trees there are to lay out, so this waits for the first
      // and then for the rest to stop arriving.
      const draws = () =>
        tab.calls.slice(before).filter((call) => call.path.startsWith("/api/draw") && call.status === 200).length;
      try {
        await until("the Tree Explorer to draw a structure", () => draws() > 0, 120_000);
        await sleep(3000);
      } catch {
        // Counted as none drawn, which is for whoever reads the answer to judge.
      }
      drawn = draws();
    }

    // What the frontend's client does with a path that is not here.
    const elsewhere = await window.amnesicFetch("/api/forward/controller/call-async", {
      method: "POST",
      body: JSON.stringify({ smiles: target }),
    });
    const said = await elsewhere.json();

    // The state file a save would write, handed to the driver's server, and
    // the name of what it holds: `state-replay` has to arrive at the same.
    const { digestOf, rowsOf } = await import(new URL("web/runtime/gateway.mjs", window.amnesic.base).href);
    const state = tab.store.save();
    const kept = await fetch("/keep/state.json", { method: "POST", body: state });
    if (!kept.ok) throw new Error(`the server did not keep the state file: ${kept.status}`);

    const tally = {};
    for (const call of tab.calls) {
      const key = `${call.method} ${call.path} ${call.status}`;
      tally[key] = (tally[key] ?? 0) + 1;
    }
    return {
      searches: [
        {
          target,
          job: job?.state ?? null,
          error: job?.error ?? null,
          result_state: result?.result_state ?? null,
          trees: result?.num_trees ?? null,
          shown,
          drawn,
          ms: searchMs,
        },
      ],
      step,
      unported: { status: elsewhere.status, detail: said.detail },
      digest: await digestOf(rowsOf(tab.store)),
      state_bytes: state.length,
      rows: Object.fromEntries(tab.store.tables().map((table) => [table, tab.store.keys(table).length])),
      missing: tab.missing,
      calls: tally,
      boot: (await tab.refresh()).timings,
      loaded: tab.info.loaded,
      versions: tab.info.versions,
      model_shown: /USING MODEL\(S\):\s*([^\n]+)/i.exec(document.body.innerText)?.[1] ?? null,
      service_worker: Boolean(navigator.serviceWorker?.controller),
      user_agent: navigator.userAgent,
    };
  };
})();
