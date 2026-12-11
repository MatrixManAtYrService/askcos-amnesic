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

// Keeping: into the store without being held, and not fetched twice.
asked.length = 0;
const keptIn = memoryStore();
const fifth = makeData({ manifest: await readManifest(text(["https://good.example/"])), store: keptIn, fetch: hosts });
const keptTold = await fifth.keep("a/b");
check("keep puts every chunk in the store", keptTold.kept && !keptTold.already && (await keptIn.list()).length === 4 && asked.length === 4);
check("and reports the file kept", fifth.report().files["a/b"].state === "kept" && fifth.report().files["a/b"].have === 1000);
asked.length = 0;
const keptAgain = await makeData({ manifest: await readManifest(text(["https://good.example/"])), store: keptIn, fetch: hosts }).keep("a/b");
check("keeping what is kept asks no host", keptAgain.already && asked.length === 0);
asked.length = 0;
const afterwards = makeData({ manifest: await readManifest(text(["https://down.example/"])), store: keptIn, fetch: hosts });
check("and what was kept is read with every host down", (await afterwards.bytes("a/b")).every((byte, index) => byte === bytes[index]) && asked.length === 0);
check("with no store nothing is fetched to keep",
  (await makeData({ manifest: await readManifest(text(["https://good.example/"])), fetch: hosts }).keep("a/b")).kept === false && asked.length === 0);
check("keeping from a host that serves other bytes fails by name",
  /altered\.example served other bytes/.test((await raised(async () =>
    makeData({ manifest: await readManifest(text(["https://altered.example/"])), store: memoryStore(), fetch: hosts }).keep("a/b"))) ?? ""));

// -- profiles -----------------------------------------------------------------------
const { against, canonical, defaultProfile, filesOf, fromFragment, readProfile, toFragment } = await import(
  pathToFileURL(join(resolve(process.argv[2]), "profile.mjs")).href
);
const world = {
  datasets: {
    free: { kind: "template_set", tier: "open", files: ["a/b"] },
    nc: { kind: "template_set", tier: "noncommercial", files: ["a/b"] },
    filter: { kind: "filter", tier: "open", files: ["a/b"] },
  },
  files: { "a/b": entry },
};
const bare = defaultProfile(world);
check("a bare visit has the open template sets and starts from one", bare.sets.join() === "free" && bare.start.set === "free" && bare.start.iterations === null);
const clockLink = fromFragment(toFragment({ sets: ["free"], start: { set: "free", iterations: null } }));
check("a profile that bounds a search by the clock survives its link, and one that does not say is 30",
  clockLink.start.iterations === null && readProfile(JSON.stringify({ format: "amnesic-profile", version: 1, sets: ["free"], start: { set: "free" } })).start.iterations === 30);
const guest = { sets: ["nc", "free", "nc"], start: { set: "nc", iterations: 12 } };
const round = fromFragment(toFragment(guest));
check("a profile survives its link", canonical(round) === canonical(guest) && round.sets.join() === "free,nc");
check("a fragment that is a place carries no profile", fromFragment("#/network?tab=IPP") === null && fromFragment("") === null);
check("a link's profile that is not one is an error", /not JSON|not base64/.test((await raised(async () => fromFragment("#profile=AAAA"))) ?? ""));
check("a profile cannot say more than a profile",
  /cannot say/.test((await raised(async () => readProfile(JSON.stringify({ ...JSON.parse(canonical(guest)), code: "https://x/" })))) ?? ""));
check("nor its manifest more than an address and a hash",
  /more than an address/.test((await raised(async () =>
    readProfile(JSON.stringify({ ...JSON.parse(canonical(guest)), manifest: { url: "https://x/m.json", sha256: "0".repeat(64), run: 1 } })))) ?? ""));
check("a manifest by reference survives",
  fromFragment(toFragment({ ...guest, manifest: { url: "https://x/m.json", sha256: "a".repeat(64) } })).manifest.sha256 === "a".repeat(64));
const heldAgainst = against({ ...round, sets: ["nc", "gone"], start: { set: "gone", iterations: 5 } }, world);
check("a set the manifest lacks is dropped and named", heldAgainst.dropped.join() === "gone" && heldAgainst.profile.sets.join() === "nc" && heldAgainst.profile.start.set === "nc");
check("a profile's files are the required ones and its sets'",
  filesOf(bare, world).map((one) => one.dataset).join() === "free,filter" && filesOf(round, world).length === 3);

// -- catalogues: chosen like sets, and all of them unless a profile says ------------
const sold = {
  datasets: { ...world.datasets, acme: { kind: "catalogue", files: ["a/b"] }, zenith: { kind: "catalogue", files: ["a/b"] } },
  files: world.files,
};
check("a bare visit has every catalogue", defaultProfile(sold).catalogues.join() === "acme,zenith");
check("a profile naming no catalogues means all of them, and says so once held against a manifest",
  round.catalogues === undefined && against(round, sold).profile.catalogues.join() === "acme,zenith");
const one = fromFragment(toFragment({ ...guest, catalogues: ["zenith", "gone"] }));
const heldOne = against(one, sold);
check("a catalogue the manifest lacks is dropped and named", heldOne.dropped.join() === "gone" && heldOne.profile.catalogues.join() === "zenith");
check("a profile's files leave out the catalogues it did not choose",
  filesOf(heldOne.profile, sold).map((file) => file.dataset).join() === "free,nc,filter,zenith" &&
  filesOf(against({ ...guest, catalogues: [] }, sold).profile, sold).every((file) => file.dataset !== "acme" && file.dataset !== "zenith"));
check("catalogues that are not a list of names are refused",
  /catalogues are not/.test((await raised(async () => readProfile(JSON.stringify({ ...JSON.parse(canonical(guest)), catalogues: "all" })))) ?? ""));

// -- precedent counts: chosen like catalogues, and only the open ones unless asked -----
const counted = {
  ...sold,
  datasets: {
    ...sold.datasets,
    free_counts: { kind: "precedents", tier: "open", files: ["a/b"] },
    big_counts: { kind: "precedents", tier: "unverified", files: ["a/b"] },
  },
};
check("a bare visit has the precedent counts anybody may use", defaultProfile(counted).precedents.join() === "free_counts");
check("a profile naming no precedent counts means the open ones, and says so once held against a manifest",
  round.precedents === undefined && against(round, counted).profile.precedents.join() === "free_counts");
const asking = against(fromFragment(toFragment({ ...guest, precedents: ["big_counts", "gone"] })), counted);
check("precedent counts that are asked for are had, and one the manifest lacks is dropped and named",
  asking.profile.precedents.join() === "big_counts" && asking.dropped.join() === "gone");
check("a profile's files leave out the precedent counts it did not choose",
  filesOf(asking.profile, counted).some((file) => file.dataset === "big_counts") &&
  filesOf(asking.profile, counted).every((file) => file.dataset !== "free_counts") &&
  filesOf(round, counted).every((file) => file.dataset !== "big_counts"));
// -- modules: chosen by name, and none unless asked ---------------------------------
const moduled = {
  ...counted,
  datasets: { ...counted.datasets, conditions: { kind: "module", tier: "open", files: ["a/b"] } },
};
check("a bare visit has no module with data of its own", defaultProfile(moduled).modules === undefined);
check("a profile naming no modules means none, and is the text it was before there were any",
  against(round, moduled).profile.modules === undefined && canonical({ ...guest, modules: [] }) === canonical(guest));
const wanting = against(fromFragment(toFragment({ ...guest, modules: ["conditions", "gone"] })), moduled);
check("a module that is asked for is had, and one the manifest lacks is dropped and named",
  wanting.profile.modules.join() === "conditions" && wanting.dropped.join() === "gone");
check("a profile's files hold a module's only where it is chosen",
  filesOf(wanting.profile, moduled).some((file) => file.dataset === "conditions") &&
  filesOf(against(round, moduled).profile, moduled).every((file) => file.dataset !== "conditions"));
check("modules that are not a list of names are refused",
  /modules are not/.test((await raised(async () => readProfile(JSON.stringify({ ...JSON.parse(canonical(guest)), modules: "all" })))) ?? ""));

check("precedents that are not a list of names are refused",
  /precedents are not/.test((await raised(async () => readProfile(JSON.stringify({ ...JSON.parse(canonical(guest)), precedents: "all" })))) ?? ""));

// -- a folder -----------------------------------------------------------------------
// A world saved into a directory and built again from its files
// (`amnesic/folder.mjs`), with a directory that is a table in memory.
{
  const { saveFolder, readFolder, folderFetch, subset, SOURCE, MANIFEST, PROFILE, SESSION } = await import(
    pathToFileURL(join(resolve(process.argv[2]), "folder.mjs")).href
  );
  const missing = () => Object.assign(new Error("not there"), { name: "NotFoundError" });
  const directory = () => {
    const files = new Map();
    const dirs = new Map();
    const handle = {
      files, dirs,
      async getDirectoryHandle(name, { create = false } = {}) {
        if (!dirs.has(name)) {
          if (!create) throw missing();
          dirs.set(name, directory());
        }
        return dirs.get(name);
      },
      async getFileHandle(name, { create = false } = {}) {
        if (!files.has(name)) {
          if (!create) throw missing();
          files.set(name, new Uint8Array(0));
        }
        return {
          getFile: async () => ({ size: files.get(name).length, arrayBuffer: async () => files.get(name).slice().buffer }),
          createWritable: async () => {
            let held = new Uint8Array(0);
            return {
              write: async (what) => void (held = typeof what === "string" ? new TextEncoder().encode(what) : what.slice()),
              close: async () => void files.set(name, held),
            };
          },
        };
      },
      async removeEntry(name) {
        files.delete(name);
      },
      keys: async function* () {
        yield* files.keys();
      },
    };
    return handle;
  };
  // What a browser's folder input gives: every file, by its own name.
  const filesIn = (root, under = "picked") => [
    ...[...root.files].map(([name, held]) => ({
      name, size: held.length, webkitRelativePath: `${under}/${name}`,
      text: async () => new TextDecoder().decode(held), arrayBuffer: async () => held.slice().buffer,
    })),
    ...[...root.dirs].flatMap(([name, dir]) => filesIn(dir, `${under}/${name}`)),
  ];

  const one = new Uint8Array(700).map((_, index) => (index * 7) % 253);
  const other = new Uint8Array(500).map((_, index) => (index * 3) % 241);
  const a = await chunked(one, 300);
  const b = await chunked(other, 300);
  const whole = await readManifest(JSON.stringify({
    format: FORMAT, version: VERSION, sources: ["https://good.example/"],
    datasets: {
      open_set: { kind: "template_set", tier: "open", files: ["model/open_set/model"] },
      other_set: { kind: "template_set", tier: "open", files: ["model/other_set/model"] },
    },
    files: { "model/open_set/model": a.entry, "model/other_set/model": b.entry },
  }), "https://app.example/manifest.json");
  const kept = memoryStore();
  for (const chunk of a.chunks) await kept.put(chunk.sha256, chunk.bytes);
  const chosen = against({ sets: ["open_set"], start: { set: "open_set", iterations: 7 } }, whole).profile;

  check("the part of a manifest a profile uses is a manifest, with its chunks beside it",
    Object.keys(subset(whole, chosen).datasets).join() === "open_set" && subset(whole, chosen).sources.join() === "./" &&
    (await raised(() => readManifest(JSON.stringify(subset(whole, chosen))))) === null);

  const root = directory();
  const told = await saveFolder(root, { manifest: whole, profile: chosen, store: kept, session: "{\"a\":1}" });
  check("a world is saved as a manifest, its chunks, a profile and a session",
    [...root.files.keys()].sort().join() === [MANIFEST, PROFILE, SESSION].sort().join() &&
    [...root.dirs.get("chunks").files.keys()].sort().join() === a.chunks.map((chunk) => chunk.sha256).sort().join() &&
    told.written === a.chunks.length && told.datasets.join() === "open_set",
    JSON.stringify(told));
  const again = await saveFolder(root, { manifest: whole, profile: chosen, store: kept });
  check("saved again, nothing it has is written again", again.written === 0 && again.already === a.chunks.length);
  check("what this browser does not keep is not saved, and is named",
    /model\/other_set\/model: chunk 1 of 2 is not kept/.test(
      (await raised(() => saveFolder(directory(), { manifest: whole, profile: against({ sets: ["other_set"], start: {} }, whole).profile, store: kept }))) ?? ""));
  const spoiled = memoryStore();
  for (const chunk of a.chunks) await spoiled.put(chunk.sha256, new Uint8Array(chunk.bytes.length));
  check("bytes that are no longer what they are named are not saved",
    /no longer the bytes/.test((await raised(() => saveFolder(directory(), { manifest: whole, profile: chosen, store: spoiled }))) ?? ""));

  const read = await readFolder(filesIn(root));
  check("a folder reads back as what was saved",
    read.name === "picked" && canonical(read.profile) === canonical(chosen) && read.incomplete.length === 0 &&
    (await read.session.text()) === "{\"a\":1}" && read.manifest.sources.join() === SOURCE);
  const hostsAsked = [];
  const network = async (url) => {
    hostsAsked.push(url);
    throw new Error("no network");
  };
  const built = makeData({ manifest: read.manifest, store: memoryStore(), fetch: folderFetch(read.chunks, network) });
  const back = await built.bytes("model/open_set/model");
  check("a world is built from a folder with no host asked",
    back.length === one.length && back.every((byte, index) => byte === one[index]) && hostsAsked.length === 0 &&
    Object.keys(built.report().byHost).join() === "folder", JSON.stringify(built.report().byHost));

  // A folder somebody altered: one chunk's bytes are others, of the same length.
  const altered = filesIn(root).map((file) =>
    file.name === a.chunks[0].sha256 ? { ...file, arrayBuffer: async () => new Uint8Array(file.size).buffer } : file);
  const bad = await readFolder(altered);
  const refused = await raised(() => makeData({ manifest: bad.manifest, fetch: folderFetch(bad.chunks, network) }).bytes("model/open_set/model"));
  check("a folder's altered chunk is refused by name, and no host is asked for it",
    /folder served other bytes/.test(refused ?? "") && hostsAsked.length === 0, refused ?? "");
  const short = await readFolder(filesIn(root).filter((file) => file.name !== a.chunks[1].sha256));
  check("a folder that lacks a chunk says which dataset is not whole", short.incomplete.join() === "open_set");
  check("a folder with no manifest is not one",
    /no manifest\.json/.test((await raised(() => readFolder(filesIn(root).filter((file) => file.name !== MANIFEST)))) ?? ""));
}

if (failures.length) {
  console.error(`${failures.length} failed`);
  process.exit(1);
}
