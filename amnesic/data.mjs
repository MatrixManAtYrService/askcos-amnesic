// Data named by its hash, fetched from wherever holds it, and kept.
//
// A *manifest* lists the files a page can use. A file is a list of chunks,
// each named by the sha256 of its bytes; the file's own name is the sha256
// of that list (`fileIdentity`). A *source* is the address of a directory
// holding `chunks/<sha256>`, and is a hint: whatever a source answers is
// hashed before it is used, so a host that serves other bytes is refused by
// name and the next source is asked. A second host carrying the same bytes
// is simply another source.
//
// What has been fetched and checked is put in a *store*, by hash, and read
// from there the next time. A store is a directory with the layout a source
// serves, so the browser's origin storage, a folder a user picked and a
// mirror on a static host are one format.
//
//   {
//     "format": "amnesic-manifest", "version": 1,
//     "sources": ["data/"],                    relative to the manifest's address
//     "datasets": { name: { kind, licence, tier, derived_from, download,
//                           memory, files: [path] } },
//     "files": { path: { size, sha256, chunks: [{ sha256, size }] } }
//   }
//
// Imports `digest.mjs` and nothing else.
import { sha256 } from "./digest.mjs";

export const FORMAT = "amnesic-manifest";
export const VERSION = 1;
// What a git host accepts for one file is 100 MB; a chunk stays well under.
export const CHUNK = 64 * 1024 * 1024;

export const fileIdentity = (chunks) => sha256(chunks.map((one) => `${one.sha256} ${one.size}\n`).join(""));

const short = (hash) => `${hash.slice(0, 12)}…`;
const hostOf = (source) => {
  try {
    return new URL(source).host || source;
  } catch {
    return source;
  }
};

// Cut bytes into a file's manifest entry and its chunks, for whoever builds
// a manifest: `{ entry, chunks: [{ sha256, bytes }] }`.
export async function chunked(bytes, size = CHUNK) {
  const chunks = [];
  for (let at = 0; at < bytes.length || at === 0; at += size) {
    const piece = bytes.subarray(at, Math.min(at + size, bytes.length));
    chunks.push({ sha256: await sha256(piece), bytes: piece });
    if (bytes.length === 0) break;
  }
  const listed = chunks.map((one) => ({ sha256: one.sha256, size: one.bytes.length }));
  return { entry: { size: bytes.length, sha256: await fileIdentity(listed), chunks: listed }, chunks };
}

// A manifest read from text, refused when it is not one or does not agree
// with itself: every file's name must be the hash of its chunk list and its
// size their sum, and a dataset may name only files that are listed.
// `at` is the manifest's own address, which its sources are relative to.
export async function readManifest(text, at = null) {
  let manifest;
  try {
    manifest = JSON.parse(text);
  } catch {
    throw new Error("the manifest is not JSON");
  }
  if (manifest?.format !== FORMAT) throw new Error(`not a manifest: its format is ${JSON.stringify(manifest?.format)}`);
  if (manifest.version !== VERSION) throw new Error(`a manifest of version ${manifest.version}; this reads ${VERSION}`);
  for (const [path, file] of Object.entries(manifest.files ?? {})) {
    const sum = file.chunks.reduce((total, one) => total + one.size, 0);
    if (sum !== file.size) throw new Error(`the manifest's ${path}: its chunks are ${sum} bytes and it says ${file.size}`);
    if ((await fileIdentity(file.chunks)) !== file.sha256) {
      throw new Error(`the manifest's ${path}: its name is not the hash of its chunk list`);
    }
  }
  for (const [name, dataset] of Object.entries(manifest.datasets ?? {})) {
    for (const path of dataset.files ?? []) {
      if (!manifest.files?.[path]) throw new Error(`the manifest's dataset ${name} names ${path}, which it does not list`);
    }
  }
  const sources = (manifest.sources ?? []).map((one) => (at ? new URL(one, at).href : one));
  return { ...manifest, files: manifest.files ?? {}, datasets: manifest.datasets ?? {}, sources };
}

// -- stores ---------------------------------------------------------------------

// Nothing kept past the page: for a test, and for a browser with no origin
// storage to give.
export function memoryStore() {
  const held = new Map();
  return {
    kind: "memory",
    async get(hash, size) {
      const kept = held.get(hash);
      return kept && (size === undefined || kept.length === size) ? kept : null;
    },
    has: async (hash, size) => held.has(hash) && (size === undefined || held.get(hash).length === size),
    put: async (hash, bytes) => void held.set(hash, bytes.slice()),
    drop: async (hash) => void held.delete(hash),
    list: async () => [...held.keys()],
  };
}

// A directory, by the File System API: the origin's private one
// (`navigator.storage.getDirectory()`) or one a user picked. Chunks are
// `chunks/<sha256>`, as a source serves them.
//
// A chunk is checked when it is put and not again when it is read, except
// for its size: a write cut short by a closed tab leaves a short file, and
// that is found here and fetched again.
export function directoryStore(root, kind = "directory") {
  const chunks = () => root.getDirectoryHandle("chunks", { create: true });
  return {
    kind,
    async get(hash, size) {
      try {
        const file = await (await (await chunks()).getFileHandle(hash)).getFile();
        if (size !== undefined && file.size !== size) return null;
        return new Uint8Array(await file.arrayBuffer());
      } catch (error) {
        if (error?.name === "NotFoundError") return null;
        throw error;
      }
    },
    // Is it there, whole, without reading it.
    async has(hash, size) {
      try {
        const file = await (await (await chunks()).getFileHandle(hash)).getFile();
        return size === undefined || file.size === size;
      } catch (error) {
        if (error?.name === "NotFoundError") return false;
        throw error;
      }
    },
    async put(hash, bytes) {
      const handle = await (await chunks()).getFileHandle(hash, { create: true });
      if (typeof handle.createWritable === "function") {
        // Written beside and swapped in when closed.
        const writable = await handle.createWritable();
        await writable.write(bytes);
        await writable.close();
      } else {
        // A worker in a browser without `createWritable`.
        const access = await handle.createSyncAccessHandle();
        try {
          access.truncate(0);
          access.write(bytes, { at: 0 });
          access.flush();
        } finally {
          access.close();
        }
      }
    },
    async drop(hash) {
      try {
        await (await chunks()).removeEntry(hash);
      } catch (error) {
        if (error?.name !== "NotFoundError") throw error;
      }
    },
    async list() {
      const names = [];
      for await (const name of (await chunks()).keys()) names.push(name);
      return names;
    },
  };
}

// -- the fetch --------------------------------------------------------------------

// `makeData({ manifest, sources, store, fetch })`:
//
//   has(path)      is it in the manifest
//   bytes(path)    the file, every chunk from the store or fetched and checked
//   text(path)
//   keep(path)     fetch it into the store, checked, and hold none of it
//   report()       how many requests were made, what was accepted from
//                  which host, what was refused and why, what came from
//                  the store; per file, how far along it is
//
// `sources` are tried in order for each chunk, after the manifest's own.
// A chunk no source could give ends the file's load with an error naming
// the file, the chunk and what each host did.
export function makeData({ manifest, sources = [], store = null, fetch: fetching = globalThis.fetch, parallel = 4 }) {
  const all = [...new Set([...(manifest.sources ?? []), ...sources])];
  const log = { requests: [], refused: [], fromStore: 0, fromStoreBytes: 0, storeFailed: null };
  const files = {};
  const inFlight = new Map();

  const fromSource = async (source, chunk, where) => {
    const url = new URL(`chunks/${chunk.sha256}`, source).href;
    const host = hostOf(source);
    const asked = { host, url, bytes: 0, accepted: false };
    log.requests.push(asked);
    const refuse = (why) => {
      log.refused.push({ host, url, ...where, sha256: chunk.sha256, why });
      return { refused: `${host} ${why}` };
    };
    let response;
    try {
      response = await fetching(url);
    } catch (error) {
      return refuse(`could not be reached (${error?.message ?? error})`);
    }
    if (!response.ok) return refuse(`answered ${response.status}`);
    const bytes = new Uint8Array(await response.arrayBuffer());
    asked.bytes = bytes.length;
    const got = await sha256(bytes);
    if (got !== chunk.sha256) {
      return refuse(`served other bytes (${bytes.length} bytes hashing to ${short(got)}, not ${short(chunk.sha256)})`);
    }
    asked.accepted = true;
    return { bytes };
  };

  // One chunk, once, however many files or callers want it.
  const chunkBytes = (chunk, where) => {
    const running = inFlight.get(chunk.sha256);
    if (running) return running;
    const made = (async () => {
      if (store) {
        let kept = null;
        try {
          kept = await store.get(chunk.sha256, chunk.size);
        } catch (error) {
          log.storeFailed = String(error?.message ?? error);
        }
        if (kept) {
          log.fromStore += 1;
          log.fromStoreBytes += kept.length;
          return kept;
        }
      }
      const said = [];
      for (const source of all) {
        const { bytes, refused } = await fromSource(source, chunk, where);
        if (!bytes) {
          said.push(refused);
          continue;
        }
        if (store) {
          // A store that is full or refuses costs the next visit a
          // download, not this one an answer.
          try {
            await store.put(chunk.sha256, bytes);
          } catch (error) {
            log.storeFailed = String(error?.message ?? error);
          }
        }
        return bytes;
      }
      throw new Error(
        `${where.path}: chunk ${where.chunk + 1} of ${where.of} (${short(chunk.sha256)}) could not be had: ` +
          (said.length ? said.join("; ") : "there is no source to ask")
      );
    })();
    inFlight.set(chunk.sha256, made);
    made.then(() => inFlight.delete(chunk.sha256), () => inFlight.delete(chunk.sha256));
    return made;
  };

  const load = async (path) => {
    const file = manifest.files[path];
    if (!file) throw new Error(`${path} is not in the manifest`);
    const state = (files[path] = { size: file.size, have: 0, chunks: file.chunks.length, done: 0, state: "loading" });
    try {
      const whole = new Uint8Array(file.size);
      const offsets = [];
      let offset = 0;
      for (const chunk of file.chunks) {
        offsets.push(offset);
        offset += chunk.size;
      }
      let next = 0;
      const worker = async () => {
        while (next < file.chunks.length) {
          const index = next++;
          const bytes = await chunkBytes(file.chunks[index], { path, chunk: index, of: file.chunks.length });
          whole.set(bytes, offsets[index]);
          state.have += bytes.length;
          state.done += 1;
        }
      };
      await Promise.all(Array.from({ length: Math.min(parallel, file.chunks.length) }, worker));
      state.state = "ready";
      return whole;
    } catch (error) {
      state.state = "failed";
      state.error = String(error?.message ?? error);
      throw error;
    }
  };

  // Fetch a file into the store and hold none of it: for a page that
  // gathers everything it was allowed before it is asked anything, so that
  // afterwards no host need be asked. What the store already has is not
  // read. With no store there is nowhere to keep it, and nothing is fetched.
  const keep = async (path) => {
    const file = manifest.files[path];
    if (!file) throw new Error(`${path} is not in the manifest`);
    if (!store) return { kept: false };
    const state = (files[path] = { size: file.size, have: 0, chunks: file.chunks.length, done: 0, state: "keeping", already: 0 });
    try {
      let next = 0;
      const worker = async () => {
        while (next < file.chunks.length) {
          const index = next++;
          const chunk = file.chunks[index];
          let there = false;
          try {
            there = await store.has(chunk.sha256, chunk.size);
          } catch (error) {
            log.storeFailed = String(error?.message ?? error);
          }
          if (there) state.already += chunk.size;
          else await chunkBytes(chunk, { path, chunk: index, of: file.chunks.length });
          state.have += chunk.size;
          state.done += 1;
        }
      };
      await Promise.all(Array.from({ length: Math.min(parallel, file.chunks.length) }, worker));
      if (log.storeFailed) throw new Error(`${path} was fetched and could not be kept: ${log.storeFailed}`);
      state.state = "kept";
      return { kept: true, already: state.already === file.size };
    } catch (error) {
      state.state = "failed";
      state.error = String(error?.message ?? error);
      throw error;
    }
  };

  return {
    manifest,
    sources: all,
    has: (path) => Boolean(manifest.files[path]),
    keep,
    bytes: load,
    text: async (path) => new TextDecoder().decode(await load(path)),
    report: () => ({
      sources: all.map(hostOf),
      store: store?.kind ?? null,
      storeFailed: log.storeFailed,
      // Every request made of any host, answered or not; then what was
      // accepted, in chunks and in bytes by host.
      requests: log.requests.length,
      accepted: log.requests.filter((one) => one.accepted).length,
      byHost: log.requests.reduce((hosts, one) => {
        if (one.accepted) hosts[one.host] = (hosts[one.host] ?? 0) + one.bytes;
        return hosts;
      }, {}),
      fromStore: log.fromStore,
      fromStoreBytes: log.fromStoreBytes,
      refused: log.refused.map((one) => ({ ...one })),
      files: Object.fromEntries(Object.entries(files).map(([path, one]) => [path, { ...one }])),
    }),
  };
}
