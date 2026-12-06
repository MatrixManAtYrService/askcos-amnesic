// The page's half of the runtime: the dispatcher, the queue and the state,
// with the worker behind them.
//
// `bootTab({ base, model })` starts the worker, waits for it to load
// everything, and returns the one object a page needs:
//
//   dispatch({ method, url, body }) -> { status, body }    every `/api/` call
//   store                                                   amnesic/state.mjs
//   jobs                                                    amnesic/jobs.mjs
//   runtime                                                 calls into the worker
//   info                                                    timings, versions, datasets
//
// `base` is the URL of the directory the build was laid out in, with a
// trailing slash.
import { client } from "../../amnesic/rpc.mjs";
import { makeJobs } from "../../amnesic/jobs.mjs";
import { makeStore } from "../../amnesic/state.mjs";
import { makeGateway } from "./gateway.mjs";

export async function bootTab({ base, model = "bkms_metabolic", build = {} }) {
  const worker = new Worker(new URL("web/runtime/worker.mjs", base), { type: "module" });
  const failed = new Promise((_, reject) => {
    worker.addEventListener("error", (event) => reject(new Error(`the runtime worker failed: ${event.message}`)));
  });
  const remote = client(worker);
  const info = await Promise.race([remote.call("boot", { base, model }), failed]);

  const runtime = {
    search: (...args) => remote.call("search", ...args),
    replay: (...args) => remote.call("replay", ...args),
    spent: () => remote.call("spent"),
    expand: (...args) => remote.call("expand", ...args),
    replayExpansion: (...args) => remote.call("replayExpansion", ...args),
    scscores: (...args) => remote.call("scscores", ...args),
    priced: (...args) => remote.call("priced", ...args),
    chemistry: (...args) => remote.call("chemistry", ...args),
    sources: () => remote.call("sources"),
  };
  const store = makeStore({ build: { ...build, versions: info.versions }, datasets: info.datasets });
  const jobs = makeJobs();
  const gateway = makeGateway({ runtime, store, jobs, model });
  return { ...gateway, store, jobs, runtime, info, worker };
}
