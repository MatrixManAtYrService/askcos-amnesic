// A folder that holds a world: what a page was built from, and what was
// made in it.
//
//   manifest.json           the datasets saved, and their files by hash
//   chunks/<sha256>         every chunk of those files
//   profile.json            which of them were enabled, and what a search starts from
//   session.amnesic.json    the session, as the amnesic view saves it
//
// The first two are the layout a source serves (`data.mjs`), so a folder on
// a disk, the same folder behind any static host, and a public mirror are
// one format. The other two are what a link and a session file carry.
//
// Saving needs a directory a page may write (the File System Access API,
// which Chromium has). Loading needs only the files, by name, as a
// `<input type="file" webkitdirectory>` gives them in every browser: a
// chunk's name is its hash, so where in the folder it sat does not matter.
// What is read from a folder is checked as what is fetched from a host is.
//
// Imports `data.mjs`, `digest.mjs` and `profile.mjs`.
import { directoryStore, readManifest } from "./data.mjs";
import { sha256 } from "./digest.mjs";
import { canonical, filesOf, readProfile } from "./profile.mjs";

export const MANIFEST = "manifest.json";
export const PROFILE = "profile.json";
export const SESSION = "session.amnesic.json";
// The folder as a source. Not an address anything can be fetched from: the
// fetch below answers it from the files.
export const SOURCE = "folder://folder/";

// The part of a manifest a profile uses, as a manifest of its own whose
// chunks are beside it.
export function subset(manifest, profile) {
  const wanted = filesOf(profile, manifest);
  const names = new Set(wanted.map((one) => one.dataset));
  const paths = new Set(wanted.map((one) => one.path));
  return {
    ...manifest,
    sources: ["./"],
    datasets: Object.fromEntries(Object.entries(manifest.datasets).filter(([name]) => names.has(name))),
    files: Object.fromEntries(Object.entries(manifest.files).filter(([path]) => paths.has(path))),
  };
}

const writeText = async (root, name, text) => {
  const writable = await (await root.getFileHandle(name, { create: true })).createWritable();
  await writable.write(text);
  await writable.close();
};

// Write a world into `root`, a directory handle. `store` is where this
// browser keeps what it fetched; every chunk is hashed again on its way
// out, so a folder holds only bytes that are what they are named.
// `session` is a session file's text, or null. `said({ done, of })` as it
// goes. A chunk the folder already has, whole, is not written again.
export async function saveFolder(root, { manifest, profile, store, session = null, said = () => {} }) {
  const { manifest: _elsewhere, ...own } = profile;
  const part = subset(manifest, own);
  const out = directoryStore(root, "folder");
  const chunks = new Map();
  for (const [path, file] of Object.entries(part.files)) {
    file.chunks.forEach((chunk, index) => {
      if (!chunks.has(chunk.sha256)) chunks.set(chunk.sha256, { ...chunk, path, index, of: file.chunks.length });
    });
  }
  const told = { chunks: chunks.size, bytes: 0, written: 0, already: 0 };
  let done = 0;
  for (const chunk of chunks.values()) {
    if (await out.has(chunk.sha256, chunk.size)) told.already += 1;
    else {
      const bytes = store ? await store.get(chunk.sha256, chunk.size) : null;
      const where = `${chunk.path}: chunk ${chunk.index + 1} of ${chunk.of}`;
      if (!bytes) throw new Error(`${where} is not kept in this browser, so there is nothing to save it from`);
      if ((await sha256(bytes)) !== chunk.sha256) throw new Error(`${where}, as this browser kept it, is no longer the bytes it is named for`);
      await out.put(chunk.sha256, bytes);
      told.written += 1;
    }
    told.bytes += chunk.size;
    said({ done: ++done, of: chunks.size });
  }
  await writeText(root, MANIFEST, JSON.stringify(part));
  await writeText(root, PROFILE, canonical(own));
  if (session !== null) await writeText(root, SESSION, session);
  return { ...told, datasets: Object.keys(part.datasets).sort(), session: session !== null };
}

// A folder's manifest: read and checked as any is, and with the folder as
// its one source, whatever it says of others.
export async function folderManifest(text) {
  return { ...(await readManifest(text, `${SOURCE}${MANIFEST}`)), sources: [SOURCE] };
}

// What a folder holds, from its files (anything with `name`, `text()` and
// `arrayBuffer()`: a `File`). `{ name, text, manifest, profile, session,
// chunks, incomplete }`: `text` the manifest's own, `profile` null when
// the folder has none, `session` a file or null, `chunks` the files by
// hash, and `incomplete` the datasets the manifest lists that the folder
// does not wholly have.
export async function readFolder(files) {
  const list = [...files];
  const named = (name) => list.find((one) => one.name === name) ?? null;
  const about = named(MANIFEST);
  if (!about) throw new Error(`this folder has no ${MANIFEST}: it is not one saved from this page`);
  const text = await about.text();
  const manifest = await folderManifest(text);
  const profileFile = named(PROFILE);
  const profile = profileFile ? readProfile(await profileFile.text()) : null;
  const chunks = {};
  for (const one of list) if (/^[0-9a-f]{64}$/.test(one.name)) chunks[one.name] = one;
  const incomplete = Object.entries(manifest.datasets)
    .filter(([, dataset]) => dataset.files.some((path) => manifest.files[path].chunks.some((chunk) => chunks[chunk.sha256]?.size !== chunk.size)))
    .map(([name]) => name);
  const path = about.webkitRelativePath ?? "";
  return { name: path.includes("/") ? path.split("/")[0] : "", text, manifest, profile, session: named(SESSION), chunks, incomplete };
}

// A fetch that answers the folder's addresses from its files and leaves
// every other address to `fetching`.
export const folderFetch = (chunks, fetching = globalThis.fetch) => async (url, ...more) => {
  if (!String(url).startsWith(SOURCE)) return fetching(url, ...more);
  const file = chunks[String(url).slice(`${SOURCE}chunks/`.length)];
  if (!file) return { ok: false, status: 404 };
  return { ok: true, status: 200, arrayBuffer: () => file.arrayBuffer() };
};
