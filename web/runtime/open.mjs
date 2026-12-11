// Where a worker's data comes from: the manifest, the sources it names, and
// the origin's own storage. Shared by the runtime's worker and by each
// module that has a worker of its own, so that all of them read one
// manifest, check every piece alike and keep it in one place.
import { directoryStore, makeData, readManifest } from "../../amnesic/data.mjs";
import { sha256 } from "../../amnesic/digest.mjs";
import { folderFetch, folderManifest } from "../../amnesic/folder.mjs";

// The origin's private directory, where the browser has one to give. A
// private window may refuse, and then nothing is kept and everything works.
export async function originStore() {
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
export async function openData(base, sources, named, folder = null) {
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
