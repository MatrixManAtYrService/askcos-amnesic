// Build-time check of `amnesic/data.mjs`, with no network: a `fetch` that
// answers from a table, one host of which serves other bytes.
//
// usage: node check.mjs <directory holding data.mjs>
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const { chunked, makeData, memoryStore, readManifest, FORMAT, VERSION } = await import(
  pathToFileURL(join(resolve(process.argv[2]), "data.mjs")).href
);

const failures = [];
const check = (what, ok, detail = "") => {
  console.log(`${ok ? "ok  " : "FAIL"} ${what}${detail ? `: ${detail}` : ""}`);
  if (!ok) failures.push(what);
};
const raised = async (body) => {
  try {
    await body();
    return null;
  } catch (error) {
    return error.message;
  }
};

const bytes = new Uint8Array(1000).map((_, index) => index % 251);
const { entry, chunks } = await chunked(bytes, 300);
const text = (sources, files = { "a/b": entry }) =>
  JSON.stringify({ format: FORMAT, version: VERSION, sources, datasets: { x: { files: ["a/b"] } }, files });
const served = Object.fromEntries(chunks.map((one) => [one.sha256, one.bytes]));
const asked = [];
const hosts = async (url) => {
  const { host, pathname } = new URL(url);
  asked.push(host);
  const hash = pathname.split("/").pop();
  if (host === "altered.example") return { ok: true, arrayBuffer: async () => new Uint8Array(300).buffer };
  if (host === "down.example") throw new Error("no route");
  return served[hash] ? { ok: true, arrayBuffer: async () => served[hash].slice().buffer } : { ok: false, status: 404 };
};

check("a file of four chunks, the last one short", entry.chunks.length === 4 && entry.chunks[3].size === 100);

// Two bad sources ahead of a good one: the file still arrives, whole.
const manifest = await readManifest(
  text(["http://altered.example/d/", "http://down.example/d/", "d/"]),
  "http://good.example/site/manifest.json"
);
check("a relative source is against the manifest's address", manifest.sources[2] === "http://good.example/site/d/");
const store = memoryStore();
const first = makeData({ manifest, store, fetch: hosts });
const got = await first.bytes("a/b");
check("the bytes are the file's", got.length === 1000 && got.every((byte, index) => byte === bytes[index]));
const report = first.report();
check("every chunk came from the host with the right bytes",
  report.requests === 12 && report.accepted === 4 && JSON.stringify(report.byHost) === '{"good.example":1000}',
  JSON.stringify(report.byHost));
check("the host serving other bytes is refused by name, four times",
  report.refused.filter((one) => one.host === "altered.example" && /served other bytes/.test(one.why)).length === 4);
check("the host that cannot be reached is named too",
  report.refused.filter((one) => one.host === "down.example").length === 4);
check("a refusal says which file and which chunk", report.refused[0].path === "a/b" && report.refused[0].chunk === 0);

// A second page over the same store asks nobody.
asked.length = 0;
const second = makeData({ manifest, store, fetch: hosts });
const again = await second.bytes("a/b");
check("kept by hash: the second load asks no host",
  asked.length === 0 && second.report().requests === 0 && second.report().fromStore === 4 &&
    again.every((byte, index) => byte === bytes[index]));

// A kept chunk cut short is fetched again.
await store.put(entry.chunks[0].sha256, new Uint8Array(10));
const third = makeData({ manifest, store, fetch: hosts });
await third.bytes("a/b");
check("a kept chunk of the wrong size is fetched again", third.report().accepted === 1 && third.report().fromStore === 3);

// Only the altered host: an error that names file, chunk and host.
const only = makeData({ manifest: await readManifest(text(["http://altered.example/d/"])), fetch: hosts });
const message = await raised(() => only.bytes("a/b"));
check("with no honest source the load fails, naming the file, the chunk and the host",
  /^a\/b: chunk \d of 4 .*altered\.example served other bytes/.test(message ?? ""), message ?? "it loaded");
check("and nothing of it is reported ready", only.report().files["a/b"].state === "failed");

// A store that refuses costs nothing but the next visit.
const refusing = { kind: "full", get: async () => null, put: async () => { throw new Error("quota"); } };
const fourth = makeData({ manifest, store: refusing, fetch: hosts });
check("a store that refuses does not stop the load",
  (await fourth.bytes("a/b")).length === 1000 && fourth.report().storeFailed === "quota");

// A manifest that does not agree with itself is not read.
check("a file whose name is not the hash of its chunks is refused",
  /not the hash of its chunk list/.test((await raised(() => readManifest(text([], { "a/b": { ...entry, sha256: "00" } })))) ?? ""));
check("a file whose size is not its chunks' is refused",
  /chunks are 1000 bytes/.test((await raised(() => readManifest(text([], { "a/b": { ...entry, size: 7 } })))) ?? ""));
check("a dataset naming an unlisted file is refused",
  /does not list/.test((await raised(() => readManifest(text([], {})))) ?? ""));
check("something that is not a manifest is refused",
  /not a manifest/.test((await raised(() => readManifest("{}"))) ?? ""));
check("a file not in the manifest is an error that says so",
  /is not in the manifest/.test((await raised(() => first.bytes("nope"))) ?? ""));

if (failures.length) {
  console.error(`${failures.length} failed`);
  process.exit(1);
}
