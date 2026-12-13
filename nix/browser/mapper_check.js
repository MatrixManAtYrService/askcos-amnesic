// The atom mapper in the runtime page's own tab runtime, for a headless
// browser to call: one step with reacting atoms before the module is
// allowed and after, again, with the worker ended and started again, and
// the mapper's own route.
//
//   node nix/browser/headless.mjs <chromium> <the built page> out.json 8690 \
//     --path /runtime.html --ready __runtimeReady --call __mapperCheck \
//     --inject nix/browser/mapper_check.js
//
// The runtime page and not the hosted site: no first screen, no service
// worker, the module allowed by the script as the amnesic view allows it.
// `docs/equivalence/atom_map_rxnmapper.md` has the run this was written for.
const __mapperBody = async () => {
  const tab = window.__tab;
  const name = "atom_map_rxnmapper";
  const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
  const step = {
    smiles: "CC(=O)OCC",
    retro_backend_options: [{ retro_backend: "template_relevance", retro_model_name: "bkms_metabolic", max_num_templates: 1000, max_cum_prob: 0.999, attribute_filter: [], threshold: 0.3 }],
    banned_chemicals: [], banned_reactions: [], use_fast_filter: true, fast_filter_threshold: 0.001,
    retro_rerank_backend: "relevance_heuristic", atom_map_backend: "rxnmapper", cluster_precursors: false,
    extract_template: false, return_reacting_atoms: true, selectivity_check: false,
  };
  const ask = async (body = step) => {
    const started = performance.now();
    const submitted = await tab.dispatch({ method: "POST", url: "/api/tree-search/expand-one/call-async", body });
    if (submitted.status !== 200) return { status: submitted.status, detail: submitted.body.detail };
    for (;;) {
      const polled = await tab.dispatch({ url: `/api/legacy/celery/task/${submitted.body}/` });
      if (polled.body.complete || polled.body.failed) {
        const rows = polled.body.output?.result ?? null;
        return {
          status: 200, state: polled.body.state, ms: Math.round(performance.now() - started),
          precursors: rows?.length ?? null,
          mapped: rows?.filter((row) => row.reaction_properties.mapped_smiles).length ?? null,
          with_atoms: rows?.filter((row) => row.reaction_properties.reacting_atoms.length).length ?? null,
          all: rows?.map((row) => [row.outcome, row.reaction_properties.mapped_smiles, row.reaction_properties.reacting_atoms]) ?? null,
          failure: polled.body.failed ? JSON.stringify(polled.body).slice(0, 400) : null,
        };
      }
      await sleep(50);
    }
  };
  const listed = () => tab.parts.list().find((one) => one.name === name) ?? null;
  const out = { offered: listed(), refused: await ask() };
  tab.parts.allow(name);
  out.first = await ask();
  out.loaded = listed()?.loaded ?? null;
  out.told = await tab.parts.told(name);
  out.again = await ask();
  out.same = JSON.stringify(out.again.all) === JSON.stringify(out.first.all);
  const plain = await ask({ ...step, return_reacting_atoms: false });
  out.unasked = { precursors: plain.precursors, mapped: plain.mapped, ms: plain.ms };
  const route = await tab.dispatch({ method: "POST", url: "/api/atom-map/controller/call-sync", body: { smiles: ["CC(=O)O.CCO>>CCOC(C)=O"] } });
  out.route = { status: route.status, body: route.body };
  await tab.parts.stop(name);
  out.unloaded = !listed().loaded;
  out.reloaded = await ask();
  out.reloaded_same = JSON.stringify(out.reloaded.all) === JSON.stringify(out.first.all);
  out.agent = navigator.userAgent;
  return out;
};

window.__mapperCheck = async () => {
  try { return { steps: [await __mapperBody()] }; }
  catch (error) { return { steps: [{ threw: String(error?.stack ?? error) }] }; }
};
