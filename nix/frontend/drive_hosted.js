// A visit to the site as a public host would serve it: under a path, with
// its data on another origin.
//
// Evaluated in the shell's page by `nix/browser/headless.mjs --inject`. One
// function, `__driveHosted()`, which asks one step and one short search of
// the page's own dispatcher and says where every byte of data came from:
// which hosts were asked, what was accepted from each, what was refused and
// why, and what was already in the origin's storage. The driver's wrapper
// (`browser-hosted`) runs it as a first visit, as a second visit with the
// data's host gone, and against a host that serves other bytes.
(() => {
  const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
  const until = async (what, probe, ms = 120_000) => {
    const end = Date.now() + ms;
    for (;;) {
      let found = null;
      try {
        found = probe();
      } catch {
        // Between two drawings.
      }
      if (found) return found;
      if (Date.now() > end) throw new Error(`waited ${ms} ms for ${what}`);
      await sleep(200);
    }
  };
  const MODEL = "bkms_metabolic";
  const expandOptions = {
    template_max_count: 100,
    template_max_cum_prob: 0.995,
    retro_backend_options: [
      { retro_backend: "template_relevance", retro_model_name: MODEL, max_num_templates: 100, max_cum_prob: 0.995 },
    ],
    use_fast_filter: true,
    filter_threshold: 0.75,
    retro_rerank_backend: "relevance_heuristic",
    cluster_precursors: false,
    return_reacting_atoms: false,
  };

  window.__error = null;
  window.__hostedReady = false;
  (async () => {
    await until("the shell", () => window.amnesicShell?.ready);
    // A page whose data cannot be had still has to be driven: that it says
    // so is one of the things asked.
    window.__tab = await window.amnesicShell.ready;
    window.__hostedReady = true;
  })().catch((error) => {
    window.__error = String(error?.stack ?? error);
  });

  window.__driveHosted = async () => {
    const tab = window.__tab;
    const frame = document.querySelector("iframe");
    const out = {
      at: location.href,
      site: new URL("../", location.href).pathname,
      secure: isSecureContext,
      isolated: crossOriginIsolated,
      steps: [],
    };

    const step = async (name, body) => {
      const started = performance.now();
      let said;
      try {
        said = await body();
      } catch (error) {
        said = { threw: String(error?.message ?? error) };
      }
      out.steps.push({ name, ms: Math.round(performance.now() - started), ...said });
    };

    await step("one step", async () => {
      const answer = await tab.dispatch({
        method: "POST",
        url: "/api/tree-search/expand-one/call-sync",
        body: { smiles: "CC(=O)OCC", retro_backend_options: expandOptions.retro_backend_options, return_reacting_atoms: false },
      });
      return { status: answer.status, precursors: answer.body?.result?.length ?? null, detail: answer.body?.detail ?? null };
    });

    await step("a search", async () => {
      const submitted = await tab.dispatch({
        method: "POST",
        url: "/api/tree-search/mcts/call-async",
        body: {
          smiles: "CC(=O)Oc1ccccc1C(=O)O",
          expand_one_options: expandOptions,
          build_tree_options: {
            max_depth: 5, max_branching: 25, max_trees: 500, return_first: false, custom_buyables: [],
            max_iterations: 5, expansion_time: 1000000000, buyable_logic: "and", exploration_weight: 1.0,
          },
          enumerate_paths_options: {
            sorting_metric: "plausibility", validate_paths: true, score_trees: false, cluster_trees: false,
            path_format: "json", json_format: "nodelink", max_paths: 200,
          },
        },
      });
      if (submitted.status !== 200) return { status: submitted.status, detail: submitted.body?.detail ?? null };
      for (;;) {
        const polled = await tab.dispatch({ url: `/api/legacy/celery/task/${submitted.body}/` });
        if (polled.body.complete || polled.body.failed) {
          const result = polled.body.output?.result ?? polled.body.output ?? {};
          return {
            status: polled.status,
            state: polled.body.state,
            detail: polled.body.failed ? JSON.stringify(polled.body.output ?? null).slice(0, 400) : null,
            routes: result.uds?.pathways?.length ?? null,
            chemicals: result.stats?.total_chemicals ?? null,
          };
        }
        await sleep(250);
      }
    });

    // The frontend itself, under the path: its router's place, its service
    // worker, and a structure drawn through that worker by URL.
    await step("the frontend", async () => {
      await until("the frontend", () => frame.contentWindow.document.querySelector("#app")?.__vue_app__, 180_000);
      const inside = frame.contentWindow;
      const registration = await inside.navigator.serviceWorker?.getRegistration();
      const drawn = await inside.fetch("/api/draw/?smiles=CCO").then(
        async (response) => ({ status: response.status, type: response.headers.get("content-type"), bytes: (await response.text()).length }),
        (error) => ({ threw: String(error?.message ?? error) })
      );
      return {
        place: inside.location.pathname,
        base: inside.document.baseURI,
        worker_scope: registration ? new URL(registration.scope).pathname : null,
        controlled: Boolean(inside.navigator.serviceWorker?.controller),
        drawn,
      };
    });

    const info = await tab.refresh();
    out.loaded = info.loaded;
    out.sets = tab.sets.list().map((one) => ({ name: one.name, tier: one.tier, download: one.download, loaded: one.loaded }));
    out.data = info.data;
    out.datasets = Object.keys(tab.info.datasets ?? {}).sort();
    return out;
  };
})();
