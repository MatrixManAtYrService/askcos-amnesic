// The page's half of the runtime: the dispatcher, the queue and the state,
// with the worker behind them.
//
// `bootTab({ base, models })` starts the worker, waits for it to load
// everything, and returns the one object a page needs:
//
//   dispatch({ method, url, body }) -> { status, body }    every `/api/` call
//   store                                                   amnesic/state.mjs
//   jobs                                                    amnesic/jobs.mjs
//   runtime                                                 calls into the worker
//   info                                                    timings, what is loaded and `data` (what was
//                                                           fetched from where, kept, or refused);
//                                                           versions and datasets once the live tier is
//   live()                                                  load everything now
//   refresh()                                               bring `info` up to date
//   session                                                 save(), load(text), stale(), rows()
//
// `base` is the URL of the directory the build was laid out in, with a
// trailing slash.
import { client } from "../../amnesic/rpc.mjs";
import { makeJobs } from "../../amnesic/jobs.mjs";
import { loadStore, makeStore } from "../../amnesic/state.mjs";
import { Refused } from "../../amnesic/dispatch.mjs";
import { NAME as CONDITIONS, makeConditions } from "./context.mjs";
import { NAME as FORWARD, makeForward } from "./forward.mjs";
import { NAME as MAPPER, makeMapper } from "./mapper.mjs";
import { makeGateway } from "./gateway.mjs";

// The memory of a page with a set loaded, at or above which the set waits
// to be allowed. Between the two sets there are: 1.2 GB and several.
const HEAVY = 2e9;

// `eager` loads everything before returning, model included. Without it the
// page is ready as soon as it can replay, and the rest loads when a search,
// an expansion or a price is first asked for.
//
// `models` names the template sets to offer; left out, the manifest beside
// the runtime says. Each is fetched when a question first names it.
// `sources` are more places to ask for data, after the manifest's own.
//
// `enabled` names the template sets that may be asked: the ones a visitor
// approved (`web/shell/init.mjs`). The rest are known and refused, with
// their terms and cost, until they are allowed. Left out, every set that
// is not heavy may be asked. `manifest` names a manifest that is not the
// page's own, as `{ url, sha256 }`. `catalogues` names the buyables to read;
// left out, every catalogue the manifest has. `precedents` names the
// precedent counts to read; left out, the ones anybody may use. `folder`
// is a folder to read the data from in place of any host, as
// `{ text, chunks }` (`amnesic/folder.mjs`). `parts` names the modules with
// data of their own that may be asked (upstream's names for them, as
// `context_recommender`); left out, none.
export async function bootTab({ base, models = null, sources = [], build = {}, eager = false, enabled = null, catalogues = null, precedents = null, manifest = null, folder = null, parts = null }) {
  const worker = new Worker(new URL("web/runtime/worker.mjs", base), { type: "module" });
  const failed = new Promise((_, reject) => {
    worker.addEventListener("error", (event) => reject(new Error(`the runtime worker failed: ${event.message}`)));
  });
  const remote = client(worker);
  const info = await Promise.race([remote.call("boot", { base, models, sources, manifest, catalogues, precedents, folder }), failed]);
  Object.assign(info, { versions: null, datasets: null });

  // What a session records itself as made against is known once the live
  // tier is: the store is told then, before anything live is written to it.
  const store = makeStore({ build: { ...build }, datasets: {} });
  let loading = null;
  const live = () =>
    (loading ??= remote.call("live").then((told) => {
      Object.assign(info, told);
      Object.assign(store.datasets, told.datasets);
      store.build.versions = told.versions;
      return info;
    }));
  // A template set loads inside the call that first names it, so the call
  // says what it was answered from, and the store knows before the answer
  // is written to it.
  const afterLive = (name) => async (...args) => {
    await live();
    const answer = await remote.call(name, ...args);
    if (answer?.datasets) {
      info.datasets = { ...info.datasets, ...answer.datasets };
      Object.assign(store.datasets, answer.datasets);
    }
    return answer;
  };
  const refresh = async () => Object.assign(info, await remote.call("state"));

  // -- the debug recording ----------------------------------------------------------
  // Off unless started. While on, every request the application makes of
  // the gateway and every question the gateway puts to a module is kept,
  // with its answer or its failure, in the order they happened. It holds
  // everything that was typed, and what was refused, which no session row
  // does. The module events carry the requests and recordings that
  // `verify/askcos_verify/debug.py` turns into the files the comparisons read.
  let recording = null;
  const watched = (kind, name, call) => async (...args) => {
    if (!recording) return call(...args);
    const event = { kind, name, at: Date.now(), args };
    recording.events.push(event);
    try {
      const result = await call(...args);
      Object.assign(event, { ms: Date.now() - event.at, result });
      return result;
    } catch (error) {
      Object.assign(event, { ms: Date.now() - event.at, error: String(error?.message ?? error) });
      throw error;
    }
  };
  const debug = {
    recording: () => Boolean(recording && !recording.stopped),
    events: () => recording?.events.length ?? 0,
    start() {
      recording = { started: new Date().toISOString(), stopped: null, events: [] };
    },
    stop() {
      if (recording && !recording.stopped) recording.stopped = new Date().toISOString();
    },
    // The file, or null when nothing was recorded.
    save() {
      if (!recording) return null;
      return JSON.stringify({
        format: "amnesic-debug",
        version: 1,
        build: store.build,
        datasets: info.datasets,
        started: recording.started,
        stopped: recording.stopped,
        events: recording.events,
      });
    },
    discard() {
      recording = null;
    },
  };
  const whileRecording = (kind, name, call) => async (...args) =>
    (recording && !recording.stopped ? watched(kind, name, call) : call)(...args);

  const modules = {
    search: afterLive("search"),
    expand: afterLive("expand"),
    spent: afterLive("spent"),
    replay: (...args) => remote.call("replay", ...args),
    replayExpansion: (...args) => remote.call("replayExpansion", ...args),
    chemistry: (...args) => remote.call("chemistry", ...args),
    scscores: (...args) => remote.call("scscores", ...args),
    priced: (...args) => remote.call("priced", ...args),
    sources: () => remote.call("sources"),
    precedents: (...args) => remote.call("precedents", ...args),
    reactionBits: (...args) => remote.call("reactionBits", ...args),
    plausibility: async (...args) => {
      await live();
      return remote.call("plausibility", ...args);
    },
  };
  const runtime = Object.fromEntries(
    Object.entries(modules).map(([name, call]) => [name, whileRecording("module", name, call)])
  );
  if (eager) await live();
  const jobs = makeJobs();

  // -- the template sets, and the heavy ones --------------------------------------
  // A set whose page was measured at `HEAVY` or more is not loaded because a
  // question named it: the user allows it first, having been told what it
  // costs. A phone that followed a link to a search made with such a set
  // would otherwise fetch a gigabyte and run out of memory. Nothing is
  // remembered: a reloaded page asks again.
  const heavy = (one) => (one.memory ?? 0) >= HEAVY;
  const allowed = new Set(enabled ?? info.sets.filter((one) => !heavy(one)).map((one) => one.name));
  const gigabytes = (bytes) => `${(bytes / 1e9).toFixed(1)} GB`;
  const sets = {
    list: () =>
      info.sets.map((one) => ({
        ...one,
        heavy: heavy(one),
        allowed: allowed.has(one.name),
        loaded: Boolean(info.datasets?.[one.name]),
      })),
    // Allowing a heavy set first asks the browser for blocks of the size it
    // will need (the worker's `probe`), so that a browser which cannot hold
    // it says so before a gigabyte is fetched. The model file arrives as one
    // buffer, and ONNX Runtime was measured to keep about twice the file in
    // its one WASM memory; its peak was not measured.
    async allow(name) {
      const one = info.sets.find((set) => set.name === name);
      if (!one) throw new Error(`no template set ${name}`);
      if (heavy(one) && one.download) {
        const refused = await remote.call("probe", { wasm: 2 * one.download, buffer: one.download });
        if (refused) throw new Error(`this browser cannot hold the template set ${name}: it refused ${refused}`);
      }
      allowed.add(name);
    },
  };
  const withheld = (name) => {
    const one = info.sets.find((set) => set.name === name);
    if (!one || allowed.has(name)) return null;
    if (heavy(one)) {
      return (
        `the template set ${name} is a ${gigabytes(one.download)} download and takes about ` +
        `${gigabytes(one.memory)} of memory; allow it in the amnesic view before asking it anything`
      );
    }
    return (
      `the template set ${name} was not chosen for this session` +
      (one.licence ? ` (its terms: ${one.licence})` : "") +
      "; allow it in the amnesic view before asking it anything"
    );
  };

  // -- the modules with a worker of their own -------------------------------------
  // A module that came with data of its own is a worker of its own
  // (`context_worker.mjs`), started when a request first needs it and not
  // before. One that was not chosen is known and refused, with its cost
  // and its terms, until it is allowed; as with a template set, the page
  // forgets the permission when it is reloaded. Stopping one ends its
  // worker, which is the only way its memory comes back, and the next
  // request starts it again from what this browser kept.
  const WORKERS = {
    [CONDITIONS]: "web/runtime/context_worker.mjs",
    [FORWARD]: "web/runtime/forward_worker.mjs",
    [MAPPER]: "web/runtime/mapper_worker.mjs",
  };
  const chosen = new Set(parts ?? []);
  const running = {};
  const start = (name) =>
    (running[name] ??= (async () => {
      const one = { worker: new Worker(new URL(WORKERS[name], base), { type: "module" }) };
      const died = new Promise((_, reject) => {
        one.worker.addEventListener("error", (event) => reject(new Error(`the ${name} worker failed: ${event.message}`)));
      });
      one.remote = client(one.worker);
      try {
        one.told = await Promise.race([one.remote.call("boot", { base, sources, manifest, folder }), died]);
      } catch (error) {
        one.worker.terminate();
        throw error;
      }
      one.ready = true;
      return one;
    })().catch((error) => {
      delete running[name];
      throw error;
    }));
  const megabytes = (bytes) => `${(bytes / 1e6).toFixed(0)} MB`;
  const own = {
    list: () =>
      (info.parts ?? []).map((one) => ({ ...one, allowed: chosen.has(one.name), loaded: Boolean(running[one.name]) })),
    allow(name) {
      if (!(info.parts ?? []).some((one) => one.name === name)) throw new Error(`no module ${name}`);
      chosen.add(name);
    },
    // What a loaded module said of itself as it started: its hash, what
    // loading took, and where its data came from. Null for one not loaded.
    async told(name) {
      return running[name] ? (await running[name]).told : null;
    },
    async stop(name) {
      const one = running[name];
      delete running[name];
      if (one) (await one.catch(() => null))?.worker.terminate();
    },
  };
  // A module's worker, started if it is not running; or why it may not be
  // asked. With `load` false, only the second.
  const asked = async (name, load) => {
    const one = (info.parts ?? []).find((part) => part.name === name);
    if (!one) throw new Refused(422, `not in this build: the data this page was built from has no ${name}`);
    if (!chosen.has(name)) {
      throw new Refused(422,
        `the module ${name} was not chosen for this session (a ${megabytes(one.download ?? 0)} download` +
        (one.licence ? `; its terms: ${one.licence}` : "") +
        "); allow it in the amnesic view before asking it anything");
    }
    return load ? start(name) : null;
  };
  const conditions = makeConditions({
    async model({ load = true } = {}) {
      const started = await asked(CONDITIONS, load);
      if (!started) return null;
      const { remote: there, told } = started;
      return {
        params: told.params,
        uncleaned: (...args) => there.call("uncleaned", ...args),
        cleaned: (...args) => there.call("cleaned", ...args),
      };
    },
    bitsOf: (smiles, params) => runtime.reactionBits(smiles, params),
  });
  const forward = makeForward({
    async predictor({ load = true } = {}) {
      const started = await asked(FORWARD, load);
      if (!started) return null;
      return { predict: (...args) => started.remote.call("predict", ...args) };
    },
    weigh: (smiles) => runtime.chemistry("exactMolWt", smiles),
  });
  const mapper = makeMapper({
    async mapper({ load = true } = {}) {
      const started = await asked(MAPPER, load);
      if (!started) return null;
      return {
        map: (...args) => started.remote.call("map", ...args),
        reactingAtoms: (...args) => started.remote.call("reactingAtoms", ...args),
      };
    },
  });
  // The modules this build's data has, whether or not they were chosen:
  // what the gateway's status lists.
  const here = (info.parts ?? []).map((part) => part.name);
  const gateway = makeGateway({ runtime, store, jobs, models: info.models, withheld, conditions, forward, mapper, here });

  // -- the session file ---------------------------------------------------------
  // Saving is the store as it stands. Loading reads a file's operations into
  // the store that is already here, so a file loaded into a session that has
  // done some work is merged with it, row by row, last writer winning; into
  // a fresh page it is simply the file.
  //
  // A file says which datasets it was made against. Whether those are the
  // ones this page holds can only be said once this page has loaded its own,
  // and loading a file must not be what makes it fetch a model. So the
  // answer is `null` until the live tier is in, and a list of names after.
  const madeAgainst = [];
  const stale = () => {
    if (!info.datasets) return null;
    const names = new Set();
    for (const theirs of madeAgainst) {
      for (const [name, one] of Object.entries(theirs)) {
        if (info.datasets[name] && info.datasets[name].sha256 !== one.sha256) names.add(name);
      }
    }
    return [...names].sort();
  };
  const session = {
    save: () => store.save(),
    // Throws `Unreadable` for a file that is not one, is of another version,
    // or was made against a dataset schema this build does not read.
    load(text) {
      const { store: read } = loadStore(text, info.datasets ? { expect: { datasets: info.datasets } } : {});
      const { ops } = JSON.parse(read.save());
      let applied = 0;
      for (const op of ops) applied += store.apply(op) ? 1 : 0;
      madeAgainst.push(read.datasets);
      return { operations: ops.length, applied, stale: stale() };
    },
    stale,
    // Forget rows: one table's, a template set's, or all. The rows leave the
    // store without a trace (`forget`, not `delete`): a file saved afterwards
    // does not hold them, and a file saved before brings them back.
    // Nothing is left pointing at what is gone: a search goes with any
    // expansion it was told, and a result with its search. A template set's
    // rows are the expansions asked of it and what follows from them.
    clear({ table = null, set = null } = {}) {
      const names = (row) => (row.request?.options?.backends ?? []).some((backend) => backend.retro_model_name === set);
      const chosen = (one) =>
        new Set(
          store.keys(one).filter((key) =>
            set !== null ? one === "expansions" && names(store.get(one, key)) : table === null || table === one)
        );
      const expansions = chosen("expansions");
      const searches = chosen("searches");
      for (const key of store.keys("searches")) {
        if (Object.values(store.get("searches", key).expansions ?? {}).some((one) => expansions.has(one))) searches.add(key);
      }
      const results = chosen("results");
      for (const key of store.keys("results")) {
        if (searches.has(store.get("results", key).search)) results.add(key);
      }
      const doomed = { expansions, searches, results };
      for (const one of store.tables()) doomed[one] ??= chosen(one);
      const cleared = {};
      for (const [one, keys] of Object.entries(doomed)) {
        for (const key of keys) store.forget(one, key);
        if (keys.size) cleared[one] = keys.size;
      }
      return cleared;
    },
    rows: () => Object.fromEntries(store.tables().map((table) => [table, store.keys(table).length])),
  };

  const dispatch = (request) =>
    whileRecording("gateway", `${request.method ?? "GET"} ${request.url}`, gateway.dispatch)(request);
  // Fetch files into the browser's store ahead of any question, so that
  // answering one asks no host.
  const keep = (paths) => remote.call("keep", paths);
  return { ...gateway, dispatch, store, jobs, runtime, info, worker, live, refresh, session, sets, parts: own, debug, keep };
}
