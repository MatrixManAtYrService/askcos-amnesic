// A visit to the site as a public host would serve it: under a path, with
// its data on another origin.
//
// Evaluated in the shell's page by `nix/browser/headless.mjs --inject`. One
// function, `__driveHosted()`, which asks one step and one short search of
// the page's own dispatcher and says where every byte of data came from:
// which hosts were asked, what was accepted from each, what was refused and
// why, and what was already in the origin's storage. The driver's wrapper
// (`browser-hosted`) runs it as a first visit, as a second visit with the
// data's host gone, by a link that asks for another template set, and
// against a host that serves other bytes.
//
// Before any of that it meets the first screen (`web/shell/init.mjs`): it
// notes what the page had asked of any host before anything was approved,
// approves what the screen offers, runs, and then has every host named in
// `window.__hostedUnplug` stop answering, so that what follows is answered
// with no host there.
//
// `window.__hostedSave`: at the end, the visit's world is saved to a folder
// (`amnesic/folder.mjs`) and every file of it handed to the driver, by the
// one door a page has. `window.__hostedFolder` names where a driver has
// put such a folder's files: the first screen is given them, as a visitor
// picking the folder gives them, before anything is approved. A driver
// cannot press a browser's own folder dialog, so that dialog is the one
// part of either that is not driven.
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
  // The template set asked is the one the approved profile starts from.
  const optionsFor = (model) => ({
    template_max_count: 100,
    template_max_cum_prob: 0.995,
    retro_backend_options: [
      { retro_backend: "template_relevance", retro_model_name: model, max_num_templates: 100, max_cum_prob: 0.995 },
    ],
    use_fast_filter: true,
    filter_threshold: 0.75,
    retro_rerank_backend: "relevance_heuristic",
    cluster_precursors: false,
    return_reacting_atoms: false,
  });

  window.__error = null;
  window.__hostedReady = false;
  window.__hostedInit = null;
  (async () => {
    await until("the shell", () => window.amnesicShell?.init);
    const init = window.amnesicShell.init;
    await init.started;
    // The first screen, before anybody has approved anything: what it
    // offers, and everything this page has asked any host for so far.
    const asked = performance.getEntriesByType("resource").map((one) => ({
      host: new URL(one.name).host,
      path: new URL(one.name).pathname,
      bytes: one.transferSize || one.encodedBodySize || 0,
    }));
    const before = {
      state: init.state().state,
      profile: init.profile(),
      requests: asked.length,
      bytes: asked.reduce((sum, one) => sum + one.bytes, 0),
      hosts: [...new Set(asked.map((one) => one.host))],
      largest: asked.sort((a, b) => b.bytes - a.bytes).slice(0, 3),
      cached: globalThis.caches ? (await (await caches.open("amnesic-code")).keys()).length : null,
    };
    if (window.__hostedFolder) {
      const names = await (await fetch(new URL("list.json", window.__hostedFolder))).json();
      const files = [];
      for (const name of names) {
        const response = await fetch(new URL(name, window.__hostedFolder));
        if (!response.ok) throw new Error(`${name}: ${response.status}`);
        files.push(new File([await response.arrayBuffer()], name.split("/").pop()));
      }
      await init.useFolder(files);
      before.folder = { ...init.folder(), files: files.length, profile: init.profile(), shown: Boolean(document.querySelector("#amnesic-from-folder")) };
    }
    // Approve what the screen offers, and run. A page whose data cannot be
    // had says so here and offers no Run: that is one of the things asked.
    let failed = null;
    try {
      await init.go();
    } catch (error) {
      failed = String(error?.message ?? error);
    }
    const after = init.state();
    // From here the page says it needs no host. Take them away.
    const unplugged = [];
    if (!failed) {
      for (const address of window.__hostedUnplug ?? []) {
        try {
          await fetch(new URL("unplug", address), { method: "POST", mode: "no-cors" });
          unplugged.push(address);
        } catch {
          // Already gone.
        }
      }
    }
    window.__hostedInit = {
      before, failed, unplugged,
      after: { state: after.state, failure: after.failure, notes: Object.fromEntries(Object.entries(after.progress).map(([name, one]) => [name, one.note])) },
      run_offered: Boolean(document.querySelector("#amnesic-run")),
      starting: window.amnesicDefaults?.starting(localStorage) ?? null,
    };
    window.__tab = failed ? null : await window.amnesicShell.ready;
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
      init: window.__hostedInit,
      steps: [],
    };
    out.steps.push({ name: "the first screen", state: out.init.after.state, failed: out.init.failed, run_offered: out.init.run_offered });
    if (!tab) return out;
    // What the session held before this visit asked anything: a folder's.
    out.session_before = { searches: tab.store.keys("searches").length, expansions: tab.store.keys("expansions").length };
    const expandOptions = optionsFor(window.amnesicShell.init.profile().start.set);
    out.model = expandOptions.retro_backend_options[0].retro_model_name;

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

    // A search with no count of iterations, as a guest's at MIT: it runs for
    // its `expansion_time`, is kept as the count it reached, and asked again
    // is that search and not another run of the clock.
    await step("by the clock", async () => {
      const request = {
        method: "POST",
        url: "/api/tree-search/mcts/call-sync",
        body: {
          smiles: "CC(C)Cc1ccc(cc1)C(C)C(=O)O",
          expand_one_options: expandOptions,
          build_tree_options: {
            max_depth: 5, max_branching: 25, max_trees: 500, return_first: false, custom_buyables: [],
            expansion_time: 4, buyable_logic: "and", exploration_weight: 1.0,
          },
          enumerate_paths_options: {
            sorting_metric: "plausibility", validate_paths: true, score_trees: false, cluster_trees: false,
            path_format: "json", json_format: "nodelink", max_paths: 200,
          },
        },
      };
      const once = await tab.dispatch(request);
      if (once.status !== 200) return { status: once.status, detail: once.body?.detail ?? null };
      const rows = tab.store.keys("searches").map((key) => tab.store.get("searches", key)).filter((row) => row.clock);
      const started = performance.now();
      const again = await tab.dispatch(request);
      return {
        status: once.status,
        iterations: once.body?.result?.stats?.total_iterations ?? null,
        clock: rows[0]?.clock ?? null,
        kept_as: rows[0]?.request?.options?.max_iterations ?? null,
        rows: rows.length,
        again_ms: Math.round(performance.now() - started),
        again_same: JSON.stringify(again.body?.result?.stats ?? 0) === JSON.stringify(once.body?.result?.stats ?? 1),
        rows_after: tab.store.keys("searches").map((key) => tab.store.get("searches", key)).filter((row) => row.clock).length,
      };
    });

    // The frontend itself, under the path: its router's place, its service
    // worker, and a structure drawn through that worker by URL.
    await step("the frontend", async () => {
      await until("the frontend", () => frame.contentWindow.document.querySelector("#app")?.__vue_app__, 180_000);
      const inside = frame.contentWindow;
      const registration = await inside.navigator.serviceWorker?.getRegistration();
      // Paracetamol has eleven bonds; drawn as upstream draws it, with the
      // amide condensed to NHAc, eight.
      const abbreviated = await inside.fetch(`/api/draw/?smiles=${encodeURIComponent("CC(=O)Nc1ccc(O)cc1")}`).then(
        async (response) => new Set(((await response.text()).match(/class='bond-\d+/g) ?? []).map((bond) => bond.split("-")[1])).size,
        () => null
      );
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
        abbreviated,
      };
    });

    // The amnesic view's link to this configuration: read back, it is the
    // profile that was approved.
    // What can be bought, and from whom: the catalogues approved on the
    // first screen, and nothing of the ones left unticked.
    await step("the buyables", async () => {
      const molecules = ["CC(N)=O", "Nc1ccc(O)cc1", "CCO"];
      const priced = await tab.runtime.priced(molecules);
      return {
        approved: window.amnesicShell.init.profile().catalogues ?? null,
        sources: await tab.runtime.sources(),
        priced: Object.fromEntries(molecules.map((smiles, at) => [smiles, priced[at]])),
      };
    });

    // How often a chemical is seen in a corpus's reactions: from the
    // precedent counts approved on the first screen, by the route the
    // frontend asks, and on the chemicals of a search.
    await step("the precedents", async () => {
      const ask = async (template_sets) =>
        (await tab.dispatch({
          method: "POST", url: "/api/historian/lookup-smiles-list/",
          body: { smiles_list: ["Nc1ccc(O)cc1", "OCC"], ...(template_sets ? { template_sets } : {}) },
        })).body;
      const searched = tab.store.keys("searches").map((key) => tab.store.get("searches", key))[0];
      const told = Object.values(searched?.request?.recording?.historian ?? {});
      return {
        approved: window.amnesicShell.init.profile().precedents ?? null,
        every: await ask(null),
        reaxys: await ask(["reaxys"]),
        bkms: await ask(["bkms"]),
        // The name the frontend sends for the BKMS set, which is not the
        // name upstream's rows carry.
        bkms_metabolic: await ask(["bkms_metabolic"]),
        search: { chemicals: told.length, counted: told.filter((one) => one.as_reactant || one.as_product).length },
      };
    });

    await step("the link", async () => {
      window.amnesicShell.show("amnesic");
      const shown = await until("the link", () => document.querySelector("#amnesic-link")?.value, 20_000);
      const { canonical, fromFragment } = await import(new URL("amnesic/profile.mjs", window.amnesicShell.base).href);
      const read = fromFragment(new URL(shown).hash);
      window.amnesicShell.show("askcos");
      return { address: shown, same: canonical(read) === canonical(window.amnesicShell.init.profile()), sets: read.sets, start: read.start };
    });

    // Reaction conditions, as the frontend's Condition Recommendation tab
    // asks for them: a task through the frontend's own fetch, polled. The
    // module is a download no search needs, so a visit that did not choose
    // it is refused by name; one that did is answered, by a worker of the
    // module's own, which is then ended and asked again.
    await step("conditions", async () => {
      const name = "context_recommender";
      const inside = frame.contentWindow;
      await until("the frontend's fetch", () => inside.amnesicFetch, 180_000);
      const post = (path, body) =>
        inside.amnesicFetch(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
      const ask = async (smiles) => {
        const started = performance.now();
        const submitted = await post("/api/context-recommender/v1/condition-uncleaned/call-async",
          { smiles, n_conditions: 10, with_smiles: false, return_scores: true });
        const said = await submitted.json();
        if (!submitted.ok) return { status: submitted.status, detail: said?.detail ?? null };
        for (;;) {
          const polled = await (await inside.amnesicFetch(`/api/legacy/celery/task/${said}/`)).json();
          if (polled.complete || polled.failed) {
            return {
              status: 200,
              state: polled.state,
              ms: Math.round(performance.now() - started),
              conditions: polled.output?.result?.conditions ?? null,
              scores: polled.output?.result?.scores ?? null,
              detail: polled.failed ? String(polled.output).slice(0, 300) : null,
            };
          }
          await sleep(50);
        }
      };
      const listed = () => tab.parts.list().find((one) => one.name === name) ?? null;
      const suzuki = "OB(O)c1ccccc1.Brc1ccc(C)cc1>>Cc1ccc(-c2ccccc2)cc1";
      const out = {
        chosen: (window.amnesicShell.init.profile().modules ?? []).includes(name),
        offered: Boolean(listed()),
        before: listed(),
        first: await ask(suzuki),
      };
      if (out.first.state !== "SUCCESS") return out;
      out.loaded = listed().loaded;
      out.told = await tab.parts.told(name);
      out.again = await ask(suzuki);
      out.same = JSON.stringify(out.again.conditions) === JSON.stringify(out.first.conditions);
      // What the frontend reads off a condition: six fields, in this order.
      out.shape = out.first.conditions.every((one) => one.length === 6 && typeof one[0] === "number" && typeof one[5] === "boolean");
      // A reaction that is not one fails as a task, and the bar says why.
      out.not_a_reaction = await ask("CCO");
      out.bar = tab.calls.filter((call) => call.detail).slice(-1)[0]?.detail ?? null;
      // Ended, its memory is given back; asked again, it starts again from
      // what this browser kept, with no host there to ask.
      await tab.parts.stop(name);
      out.unloaded = !listed().loaded;
      out.reloaded = await ask(suzuki);
      out.reloaded_same = JSON.stringify(out.reloaded.conditions) === JSON.stringify(out.first.conditions);
      out.reloaded_told = await tab.parts.told(name);
      // The other route of the same model.
      const cleaned = await post("/api/context-recommender/v1/condition-cleaned/call-sync", { smiles: suzuki, reagents: [], n_conditions: 3 });
      out.cleaned = { status: cleaned.status, result: (await cleaned.json())?.result ?? null };
      // A v2 route is another model, and is not here.
      const v2 = await post("/api/context-recommender/v2/condition/FP/call-sync", { smiles: suzuki, reagents: [], n_conditions: 3 });
      out.v2 = { status: v2.status, detail: (await v2.json())?.detail ?? null };
      return out;
    });

    // The product of a reaction, as the frontend's Product Prediction tab
    // and "Predict with conditions" ask for it: a task, polled. The forward
    // predictor is a module like the condition recommender, with its own
    // RDKit beside its networks: refused by name where it was not chosen,
    // and answered by a worker of its own where it was.
    await step("products", async () => {
      const name = "forward_wldn5";
      const inside = frame.contentWindow;
      await until("the frontend's fetch", () => inside.amnesicFetch, 180_000);
      const post = (path, body) =>
        inside.amnesicFetch(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
      const task = async (path, body) => {
        const started = performance.now();
        const submitted = await post(path, body);
        const said = await submitted.json();
        if (!submitted.ok) return { status: submitted.status, detail: said?.detail ?? null };
        for (;;) {
          const polled = await (await inside.amnesicFetch(`/api/legacy/celery/task/${said}/`)).json();
          if (polled.complete || polled.failed) {
            return { status: 200, state: polled.state, ms: Math.round(performance.now() - started), output: polled.output ?? null };
          }
          await sleep(50);
        }
      };
      // A Suzuki coupling with the conditions the recommender puts first.
      const asked = { smiles: ["OB(O)c1ccccc1.Brc1ccc(C)cc1"], backend: "wldn5", model_name: "pistachio", reagents: "O=C([O-])[O-].[K+]", solvent: "CCO.O" };
      const ask = async (body = asked) => {
        const answer = await task("/api/forward/controller/call-async", body);
        const rows = answer.output?.result?.[0] ?? null;
        return { ...answer, output: undefined, said: answer.output?.status_code ?? null, products: rows ? rows.slice(0, 5) : null, count: rows?.length ?? null };
      };
      const listed = () => tab.parts.list().find((one) => one.name === name) ?? null;
      const out = {
        chosen: (window.amnesicShell.init.profile().modules ?? []).includes(name),
        offered: Boolean(listed()),
        first: await ask(),
      };
      // What the frontend lists a forward model and its training sets from.
      const status = await (await inside.amnesicFetch("/api/admin/get-backend-status")).json();
      out.status = status.modules.find((one) => one.name === name) ?? null;
      if (out.first.state !== "SUCCESS") return out;
      out.loaded = listed().loaded;
      out.told = await tab.parts.told(name);
      out.again = await ask();
      out.same = JSON.stringify(out.again.products) === JSON.stringify(out.first.products);
      out.shape = out.first.products.every((one, i) => one.rank === i + 1 && typeof one.outcome === "string" &&
        typeof one.score === "number" && typeof one.prob === "number" && typeof one.mol_wt === "number");
      out.other_model = await ask({ ...asked, model_name: "uspto_500k" });
      // Too few atoms: upstream's service fails, and its controller's answer says so.
      out.too_small = await ask({ smiles: ["CO"] });
      // Ended, its memory is given back; asked again, it starts again from
      // what this browser kept, with no host there to ask.
      await tab.parts.stop(name);
      out.unloaded = !listed().loaded;
      out.reloaded = await ask();
      out.reloaded_same = JSON.stringify(out.reloaded.products) === JSON.stringify(out.first.products);
      out.reloaded_told = await tab.parts.told(name);
      // A sequence model is another backend, and is not here.
      const other = await post("/api/forward/controller/call-sync", { ...asked, backend: "augmented_transformer" });
      out.other_backend = { status: other.status, detail: (await other.json())?.detail ?? null };
      // "Get reaction score": the filter every search runs on, asked on its own.
      const scored = await task("/api/fast-filter/call-async", { smiles: [asked.smiles[0], "Cc1ccc(-c2ccccc2)cc1"] });
      out.score = { state: scored.state, ms: scored.ms, score: scored.output?.result?.score ?? null };
      return out;
    });

    // The atoms that change in each precursor, as the frontend's one step
    // asks for them by default (`return_reacting_atoms`). The atom mapper is
    // a module like the two above, with its own RDKit and a graph ONNX
    // Runtime runs: one step that asks for it is refused by the module's
    // name where it was not chosen, and where it was, every precursor comes
    // back mapped against the target.
    await step("reacting atoms", async () => {
      const name = "atom_map_rxnmapper";
      const inside = frame.contentWindow;
      await until("the frontend's fetch", () => inside.amnesicFetch, 180_000);
      const post = (path, body) =>
        inside.amnesicFetch(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
      const one = { smiles: "CC(=O)OCC", retro_backend_options: expandOptions.retro_backend_options, return_reacting_atoms: true };
      const ask = async (body = one) => {
        const started = performance.now();
        const submitted = await post("/api/tree-search/expand-one/call-async", body);
        const said = await submitted.json();
        if (!submitted.ok) return { status: submitted.status, detail: said?.detail ?? null };
        for (;;) {
          const polled = await (await inside.amnesicFetch(`/api/legacy/celery/task/${said}/`)).json();
          if (polled.complete || polled.failed) {
            const rows = polled.output?.result ?? null;
            const ester = rows?.find((row) => row.outcome === "CC(=O)O.CCO")?.reaction_properties ?? null;
            return {
              status: 200,
              state: polled.state,
              ms: Math.round(performance.now() - started),
              precursors: rows?.length ?? null,
              mapped: rows?.filter((row) => row.reaction_properties.mapped_smiles).length ?? null,
              with_atoms: rows?.filter((row) => row.reaction_properties.reacting_atoms.length).length ?? null,
              ester: ester && { mapped_smiles: ester.mapped_smiles, reacting_atoms: ester.reacting_atoms },
              all: rows?.map((row) => [row.outcome, row.reaction_properties.mapped_smiles, row.reaction_properties.reacting_atoms]) ?? null,
            };
          }
          await sleep(50);
        }
      };
      const listed = () => tab.parts.list().find((part) => part.name === name) ?? null;
      const out = {
        chosen: (window.amnesicShell.init.profile().modules ?? []).includes(name),
        offered: Boolean(listed()),
        // What one step starts from, as the first screen wrote it.
        asks_by_default: window.amnesicDefaults.starting(localStorage).atoms,
        first: await ask(),
      };
      const status = await (await inside.amnesicFetch("/api/admin/get-backend-status")).json();
      out.status = status.modules.find((part) => part.name === name) ?? null;
      // Not asked for, one step is what it was whether or not the mapper is here.
      const plain = await ask({ ...one, return_reacting_atoms: false });
      out.unasked = { status: plain.status, precursors: plain.precursors, mapped: plain.mapped };
      if (out.first.state !== "SUCCESS") return out;
      out.loaded = listed().loaded;
      out.told = await tab.parts.told(name);
      out.again = await ask();
      out.same = JSON.stringify(out.again.all) === JSON.stringify(out.first.all);
      // The mapper's own route, which is what anything else that wants a
      // reaction mapped asks.
      const route = await post("/api/atom-map/controller/call-sync", { smiles: ["CC(=O)O.CCO>>CCOC(C)=O"] });
      out.route = { status: route.status, body: await route.json() };
      const other = await post("/api/atom-map/controller/call-sync", { smiles: ["CC(=O)O.CCO>>CCOC(C)=O"], backend: "indigo" });
      out.other_backend = { status: other.status, detail: (await other.json())?.detail ?? null };
      // Ended, its memory is given back; asked again, it starts again from
      // what this browser kept, with no host there to ask.
      await tab.parts.stop(name);
      out.unloaded = !listed().loaded;
      out.reloaded = await ask();
      out.reloaded_same = JSON.stringify(out.reloaded.all) === JSON.stringify(out.first.all);
      out.reloaded_told = await tab.parts.told(name);
      for (const kept of ["first", "again", "reloaded"]) delete out[kept].all;
      return out;
    });

    // Built from a folder, everything above is in the folder's session and
    // was replayed. Something the session does not hold has to be worked
    // out, from the folder's data.
    if (window.__hostedFolder) {
      await step("something new", async () => {
        const answer = await tab.dispatch({
          method: "POST",
          url: "/api/tree-search/expand-one/call-sync",
          body: { smiles: "CCOC(=O)c1ccccc1", retro_backend_options: expandOptions.retro_backend_options, return_reacting_atoms: false },
        });
        return { status: answer.status, precursors: answer.body?.result?.length ?? null, detail: answer.body?.detail ?? null };
      });
    }

    const info = await tab.refresh();
    out.loaded = info.loaded;
    out.sets = tab.sets.list().map((one) => ({ name: one.name, tier: one.tier, download: one.download, loaded: one.loaded }));
    out.data = info.data;
    out.datasets = Object.keys(tab.info.datasets ?? {}).sort();
    out.hashes = Object.fromEntries(Object.entries(tab.info.datasets ?? {}).map(([name, one]) => [name, one.sha256]));
    out.session_after = { searches: tab.store.keys("searches").length, expansions: tab.store.keys("expansions").length };

    if (window.__hostedSave) {
      await step("saved to a folder", async () => {
        const origin = await navigator.storage.getDirectory();
        await origin.removeEntry("saved-world", { recursive: true }).catch(() => {});
        const root = await origin.getDirectoryHandle("saved-world", { create: true });
        const told = await window.amnesicShell.saveTo(root, window.amnesicShell.init.profile(), tab);
        // Out through the driver's door, a file at a time.
        const names = [];
        const hand = async (dir, under) => {
          for await (const [name, handle] of dir.entries()) {
            if (handle.kind === "directory") await hand(handle, `${under}${name}/`);
            else {
              const kept = await fetch(`/keep/folder.${under.replaceAll("/", ".")}${name}`, { method: "POST", body: await handle.getFile() });
              if (!kept.ok) throw new Error(`${name} was not handed over: ${kept.status}`);
              names.push(`${under}${name}`);
            }
          }
        };
        await hand(root, "");
        return { ...told, files: names.sort(), button: Boolean(document.querySelector("#amnesic-save-folder")) };
      });
    }
    return out;
  };
})();
