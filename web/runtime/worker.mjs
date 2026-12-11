// The runtime, in a worker.
//
// Everything that computes lives here: both chemistry modules, the template
// model under ONNX Runtime Web, the filter, the scorer, the planners and
// DuckDB (which starts a worker of its own). The page keeps the dispatcher,
// the job queue and the state, and reaches this through `amnesic/rpc.mjs`, so
// a search that takes minutes never blocks a frame.
//
// It is `web/runtime/assemble.mjs` with a browser's `io`. Code comes from the
// host that served the page, under the layout `nix/browser` writes. Data
// (the template sets, the filter, the scorer, the catalogue) comes through
// the manifest beside it (`amnesic/data.mjs`): in chunks named by their
// hash, from whichever source has them, each checked before it is used and
// kept in the origin's storage, so that a second visit asks no host for
// them.
//
// The worker says nothing until it is told to boot, because where the files
// are is the page's to say:
//
//     call("boot", { base, models, sources, manifest, catalogues })  ->  { timings, loaded, models, sets, data }
//     call("live")                             ->  the same, with versions and datasets
//
// `models` names the template sets to offer. Left out, the manifest says:
// each set's name, the bytes it downloads, its terms and the memory a page
// with it loaded was measured at. `sources` are more places to ask for
// chunks, after the manifest's own. `manifest` names one that is not the
// page's own, as `{ url, sha256 }`.
import { serve } from "../../amnesic/rpc.mjs";
import { directoryStore, makeData, readManifest } from "../../amnesic/data.mjs";
import { sha256 } from "../../amnesic/digest.mjs";
import { folderFetch, folderManifest } from "../../amnesic/folder.mjs";
import { assembleLazily } from "./assemble.mjs";

// The origin's private directory, where the browser has one to give. A
// private window may refuse, and then nothing is kept and everything works.
async function originStore() {
  try {
    return directoryStore(await navigator.storage.getDirectory(), "origin storage");
  } catch {
    return null;
  }
}

// The manifest is the page's own, beside the runtime, unless another is
// named: by its address and the hash of its text, and then it is used only
// if it hashes to that.
//
// Or it is a folder's (`amnesic/folder.mjs`), `{ text, chunks }`: its
// manifest's text and its chunks as files. Then the folder is the one
// source, read and checked as a host is, and no host is asked for data.
async function openData(base, sources, named, folder = null) {
  if (folder) {
    return makeData({
      manifest: await folderManifest(folder.text), sources, store: await originStore(), fetch: folderFetch(folder.chunks),
    });
  }
  const at = named?.url ?? new URL("manifest.json", base).href;
  const response = await fetch(at, { cache: "no-cache" });
  if (!response.ok) throw new Error(`${at}: ${response.status}`);
  const text = await response.text();
  if (named) {
    const got = await sha256(text);
    if (got !== named.sha256) {
      throw new Error(`${new URL(at).host} served another manifest (hashing to ${got.slice(0, 12)}…, not ${named.sha256.slice(0, 12)}…)`);
    }
  }
  const manifest = await readManifest(text, at);
  return makeData({ manifest, sources, store: await originStore() });
}

// `catalogues` names the buyables' datasets to read, or is null for every
// one the manifest has. `precedents` names the precedent counts to read, or
// is null for the ones anybody may use.
function browserIo(base, data, catalogues = null, precedents = null) {
  const where = {
    chem: "chem/",
    plannerChem: "planner-chem/",
    gatewayChem: "gateway-chem/",
    module: "module/",
    model: "model/",
    filter: "filter/",
    scorer: "scorer/",
    ort: "ort/",
    pricer: "pricer/",
  };
  const url = (kind, rel) => {
    if (!where[kind]) throw new Error(`no directory for ${kind}`);
    return new URL(where[kind] + rel, base).href;
  };
  const fetched = async (kind, rel) => {
    const response = await fetch(url(kind, rel));
    if (!response.ok) throw new Error(`${url(kind, rel)}: ${response.status}`);
    return response;
  };
  // What the manifest lists is data and comes by hash; the rest is the
  // page's own code.
  const listed = (kind, rel) => (data.has(where[kind] + rel) ? where[kind] + rel : null);
  return {
    module: (kind, rel) => import(url(kind, rel)),
    bytes: async (kind, rel) =>
      listed(kind, rel) ? data.bytes(listed(kind, rel)) : new Uint8Array(await (await fetched(kind, rel)).arrayBuffer()),
    text: async (kind, rel) => (listed(kind, rel) ? data.text(listed(kind, rel)) : (await fetched(kind, rel)).text()),
    ortWasmPaths: new URL("ort/", base).href,
    async openCatalogue({ CATALOGUE, openParquet }) {
      const duckdb = await import(new URL("duckdb/duckdb.mjs", base).href);
      // The engine's URL is absolute because its worker fetches it, and a
      // relative one would be resolved against the worker's own script.
      const engine = new Worker(new URL("duckdb/duckdb-worker.js", base));
      const db = new duckdb.AsyncDuckDB(new duckdb.ConsoleLogger(duckdb.LogLevel.WARNING), engine);
      await db.instantiate(new URL("duckdb/duckdb.wasm", base).href);
      const conn = await db.connect();
      const query = async (sql) => {
        const rows = [];
        for (const row of await conn.query(sql)) {
          rows.push({
            smiles: String(row.smiles),
            ppg: Number(row.ppg),
            source: row.source === null || row.source === undefined ? null : String(row.source),
          });
        }
        return rows;
      };
      // The extension comes from this host, pinned as it is under node.
      await openParquet(query, new URL("duckdb-extensions", base).href);
      // Whole, and not by ranges of a remote file: what a host could learn
      // from which ranges were read is what was looked up. A file for each
      // catalogue the visitor chose, in one order whatever order they were
      // chosen in.
      const paths = Object.entries(data.manifest.datasets)
        .filter(([name, one]) => one.kind === "catalogue" && (!catalogues || catalogues.includes(name)))
        .flatMap(([, one]) => one.files)
        .sort();
      const files = [];
      const parts = [];
      for (const path of paths) {
        const bytes = await data.bytes(path);
        // `registerFileBuffer` hands the buffer to the engine's worker, so
        // what is hashed is a copy that stays here.
        parts.push(bytes.slice());
        // One file is the catalogue under its usual name; several are each
        // under their own.
        const name = paths.length === 1 ? CATALOGUE : path.replaceAll("/", "-");
        await db.registerFileBuffer(name, bytes);
        files.push(name);
      }
      // What a session records itself as made against: the files chosen,
      // end to end.
      const kept = new Uint8Array(parts.reduce((sum, one) => sum + one.length, 0));
      let at = 0;
      for (const one of parts) {
        kept.set(one, at);
        at += one.length;
      }
      // The precedent counts the visitor chose, a file a corpus, beside the
      // catalogue in the same engine. Each is known by the hash the manifest
      // names it by: that is what was checked as it was fetched.
      const corpora = [];
      const counted = Object.entries(data.manifest.datasets)
        .filter(([name, one]) => one.kind === "precedents" && (precedents ? precedents.includes(name) : one.tier === "open"))
        .sort(([a], [b]) => (a < b ? -1 : 1));
      for (const [, one] of counted) {
        for (const path of one.files) {
          const name = path.replaceAll("/", "-");
          await db.registerFileBuffer(name, await data.bytes(path));
          corpora.push({ named: one.named, file: name, sha256: data.manifest.files[path].sha256 });
        }
      }
      const plain = async (sql) => [...(await conn.query(sql))].map((row) => row.toJSON());
      return {
        query,
        plain,
        files,
        precedents: corpora,
        bytes: kept,
        close() {
          conn.close();
          engine.terminate();
        },
      };
    },
  };
}

// The parts load as they are first needed (`assembleLazily`): booting brings
// the planners and the gateway's chemistry, which is enough to show a saved
// session; the catalogue and the model wait for something that asks them.
let lazy = null;
const need = () => {
  if (!lazy) throw new Error("the runtime has not been booted");
  return lazy;
};
let sets = [];
let data = null;
const state = () => ({
  timings: { ...need().timings },
  loaded: need().loaded(),
  models: sets.map((one) => one.name),
  sets,
  data: data.report(),
});
// The datasets as they stand: a template set is among them once it has loaded.
const datasets = async () => ({ ...(await need().live()).datasets });

// Ask for the largest single pieces a set will need, and let them go: one
// WASM memory and one buffer. Nothing is written to them, so this says only
// whether the browser will hand out blocks of that size, which is what a
// browser that caps either refuses. It is not a promise that the load fits.
// Returns what was refused, or null.
function probe({ wasm, buffer }) {
  try {
    new WebAssembly.Memory({ initial: Math.ceil(wasm / 65536) });
  } catch (error) {
    return `one WASM memory of ${(wasm / 1e9).toFixed(1)} GB (${error.message})`;
  }
  try {
    new ArrayBuffer(buffer);
  } catch (error) {
    return `one buffer of ${(buffer / 1e9).toFixed(1)} GB (${error.message})`;
  }
  return null;
}

serve(self, {
  probe,
  async boot({ base, models = null, sources = [], manifest = null, catalogues = null, precedents = null, folder = null }) {
    data = await openData(base, sources, manifest, folder);
    const io = browserIo(base, data, catalogues, precedents);
    const listed = Object.entries(data.manifest.datasets)
      .filter(([, one]) => one.kind === "template_set")
      .map(([name, one]) => ({ name, download: one.download, memory: one.memory, licence: one.licence, tier: one.tier }));
    sets = models ? models.map((name) => listed.find((one) => one.name === name) ?? { name }) : listed;
    lazy = assembleLazily(io, { models: sets.map((one) => one.name) });
    await lazy.replay();
    return state();
  },
  // Load everything, and say what was loaded: the versions, and the hashes a
  // saved session records itself as made against.
  async live() {
    const { versions } = await need().live();
    return { ...state(), versions, datasets: await datasets() };
  },
  state,
  // Fetch these files into the browser's store and hold none of them; how
  // far along each is shows in `state().data.files`.
  async keep(paths) {
    const told = {};
    for (const path of paths) told[path] = await data.keep(path);
    return told;
  },
  async search(planner, target, options, expandOptions, seconds = null) {
    const { text, request, expansions, expansionTexts, rounds, replayMs, clock = null } = await (await need().live()).search(
      planner, target, options, expandOptions, seconds
    );
    return { text, request, expansions, expansionTexts, rounds, replayMs, clock, datasets: await datasets() };
  },
  async replay(planner, requestText) {
    const found = (await need().replay()).planners[planner];
    if (!found) throw new Error(`no planner called ${planner}`);
    return found.replay(requestText);
  },
  spent: async () => (await need().live()).services.spent,
  async expand(smiles, options) {
    const { answer, text, request, rounds } = await (await need().live()).expand(smiles, options);
    return { answer, text, request, rounds, datasets: await datasets() };
  },
  replayExpansion: async (requestText) => (await need().replay()).modules.expand_one.expandRecorded(requestText),
  scscores: async (list) => (await need().scoring()).scscores(list),
  priced: async (list) => (await need().catalogue()).priced(list),
  chemistry: (op, ...args) => need().chemistry(op, ...args),
  sources: async () => (await need().catalogue()).sources(),
  precedents: async (list, named = null) => (await need().catalogue()).counted(list, named),
});
