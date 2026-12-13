// The runtime in a tab, as an instrument: boot it, put upstream's own
// requests to it through the dispatcher, and hand back what it answered and
// the state file it leaves.
//
// The page talks to the runtime the way upstream's frontend will: POST
// `call-async`, take the task id, poll the task until it is complete. So what
// is measured here is the path a user's search takes, not a shortcut to it.
import { bootTab } from "./web/runtime/tab.mjs";
import { digestOf, rowsOf } from "./web/runtime/gateway.mjs";

const out = document.getElementById("log");
const results = document.getElementById("results");
const say = (line) => {
  out.textContent += `${line}\n`;
  out.scrollTop = out.scrollHeight;
  console.log(line);
};
const heapMB = () => (performance.memory ? Math.round(performance.memory.usedJSHeapSize / 1e6) : null);
const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

let tab;

async function boot() {
  const started = performance.now();
  tab = await bootTab({ base: new URL("./", location.href).href, eager: true });
  // A driver's page: every set the host holds may be asked, the heavy ones
  // too, which a visitor's page keeps back until its user allows them.
  for (const one of tab.sets.list()) await tab.sets.allow(one.name);
  say(`booted in ${Math.round(performance.now() - started)} ms: ${JSON.stringify(tab.info.timings)}`);
  say(`versions ${JSON.stringify(tab.info.versions)}`);
  for (const id of ["run", "save"]) document.getElementById(id).disabled = false;
  window.__tab = tab;
}

// One request the way the frontend makes it: submit, then poll.
async function searchOnce(planner, body) {
  const started = performance.now();
  const submitted = await tab.dispatch({ method: "POST", url: `/api/tree-search/${planner}/call-async`, body });
  if (submitted.status !== 200) return { status: submitted.status, detail: submitted.body.detail, polls: 0, ms: 0 };
  let polls = 0;
  for (;;) {
    const polled = await tab.dispatch({ url: `/api/legacy/celery/task/${submitted.body}/` });
    polls += 1;
    if (polled.body.complete || polled.body.failed) {
      const job = tab.jobs.get(submitted.body);
      return {
        status: polled.status,
        state: polled.body.state,
        output: polled.body.output,
        live: job.value?.live ?? null,
        key: job.value?.key ?? null,
        polls,
        ms: Math.round(performance.now() - started),
      };
    }
    await sleep(250);
  }
}

const parseCases = (text) =>
  text
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line !== "" && !line.startsWith("#"))
    .map((line) => JSON.parse(line));

async function runSearches() {
  const cases = parseCases(await (await fetch("./runtime-cases.jsonl")).text());
  say(`searching ${cases.length} case(s)...`);
  const searches = [];
  for (const one of cases) {
    const found = await searchOnce(one.planner, one.body);
    const result = found.output?.result;
    const line = {
      id: one.id,
      planner: one.planner,
      target: one.body.smiles,
      status: found.status,
      state: found.state ?? null,
      detail: found.detail ?? (typeof found.output === "string" ? found.output : found.output?.message) ?? null,
      live: found.live,
      key: found.key,
      ms: found.ms,
      polls: found.polls,
      stats: result?.stats ?? null,
      routes: result?.uds?.pathways?.length ?? null,
    };
    searches.push(line);
    say(JSON.stringify(line));
  }

  // The first case again. It is in the store now, so it has to come back by
  // replay: no model, no catalogue, and the same search key.
  let again = null;
  const first = cases.find((one, i) => searches[i].state === "SUCCESS");
  if (first) {
    const found = await searchOnce(first.planner, first.body);
    again = { id: first.id, live: found.live, ms: found.ms, state: found.state };
    say(`again, from the store: ${JSON.stringify(again)}`);
  }

  const state = tab.store.save();
  const digest = await digestOf(rowsOf(tab.store));
  const where = await (await fetch("/keep/state.json", { method: "POST", body: state })).text().catch(String);
  const report = {
    searches,
    again,
    digest,
    state_bytes: state.length,
    state_kept: where,
    rows: { searches: tab.store.keys("searches").length, expansions: tab.store.keys("expansions").length },
    boot: tab.info.timings,
    versions: tab.info.versions,
    datasets: tab.info.datasets,
    spent: await tab.runtime.spent(),
    not_in_this_build: tab.missing,
    heap_mb: heapMB(),
    user_agent: navigator.userAgent,
  };
  say(`digest ${digest}; state ${(state.length / 1e6).toFixed(2)} MB`);
  results.textContent = JSON.stringify(report, null, 2);
  window.__report = report;
  return report;
}

function saveState() {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([tab.store.save()], { type: "application/json" }));
  link.download = "askcos-state.json";
  link.click();
  URL.revokeObjectURL(link.href);
}

document.getElementById("run").addEventListener("click", runSearches);
document.getElementById("save").addEventListener("click", saveState);
window.__runSearches = runSearches;

boot().then(
  () => {
    window.__runtimeReady = true;
  },
  (error) => {
    say(`FAILED: ${error?.stack ?? error}`);
    window.__error = String(error);
  }
);
