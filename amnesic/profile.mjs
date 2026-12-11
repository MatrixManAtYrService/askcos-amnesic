// A profile: the configuration of the back end a page builds for itself.
//
//   {
//     "format": "amnesic-profile", "version": 1,
//     "sets": ["reaxys"],                         template sets enabled
//     "catalogues": ["mcule", "chemspace"],       buyables enabled; left out, all there are
//     "precedents": ["precedents_reaxys"],        precedent counts enabled; left out, the
//                                                 ones anybody may use
//     "modules": ["context_recommender"],         modules with data of their own, by
//                                                 upstream's names; left out, none
//     "start": { "set": "reaxys", "iterations": 30 },   what a search starts from;
//                                                 iterations null: by the clock, thirty
//                                                 seconds, as a guest's at MIT; left out, 30
//     "manifest": { "url": "https://…/manifest.json", "sha256": "…" }   optional
//   }
//
// A link carries one in its fragment, `#profile=<base64url of the JSON>`,
// which a browser sends to no host. It names data and settings and nothing
// else: a key this does not know is refused, so a link cannot grow a way to
// name code. Data that is not the page's own is given by reference, a
// manifest's address and the hash of its text, never the manifest.
//
// Imports nothing.

export const FORMAT = "amnesic-profile";
export const VERSION = 1;
export const ITERATIONS = 30;

const unique = (list) => [...new Set(list)];

// A profile in one spelling, so that two that mean the same are equal as
// text: what is remembered as approved is compared this way.
export function canonical(profile) {
  const out = {
    format: FORMAT,
    version: VERSION,
    sets: unique(profile.sets ?? []).sort(),
    start: { set: profile.start?.set ?? null, iterations: profile.start?.iterations === undefined ? ITERATIONS : profile.start.iterations },
  };
  if (profile.catalogues) out.catalogues = unique(profile.catalogues).sort();
  if (profile.precedents) out.precedents = unique(profile.precedents).sort();
  // None and not said are one thing, and are spelled as not said, so that a
  // profile made before there were modules is the text it was.
  if (profile.modules?.length) out.modules = unique(profile.modules).sort();
  if (profile.manifest) out.manifest = { url: profile.manifest.url, sha256: profile.manifest.sha256 };
  return JSON.stringify(out);
}

// Read and refuse: anything that is not exactly a profile.
export function readProfile(text) {
  let read;
  try {
    read = JSON.parse(text);
  } catch {
    throw new Error("the profile is not JSON");
  }
  if (read?.format !== FORMAT) throw new Error(`not a profile: its format is ${JSON.stringify(read?.format)}`);
  if (read.version !== VERSION) throw new Error(`a profile of version ${read.version}; this reads ${VERSION}`);
  const known = { format: 1, version: 1, sets: 1, catalogues: 1, precedents: 1, modules: 1, start: 1, manifest: 1 };
  for (const key of Object.keys(read)) {
    if (!known[key]) throw new Error(`the profile has ${JSON.stringify(key)}, which a profile cannot say`);
  }
  if (!Array.isArray(read.sets) || read.sets.some((one) => typeof one !== "string")) {
    throw new Error("the profile's sets are not a list of names");
  }
  if (read.catalogues !== undefined && (!Array.isArray(read.catalogues) || read.catalogues.some((one) => typeof one !== "string"))) {
    throw new Error("the profile's catalogues are not a list of names");
  }
  if (read.precedents !== undefined && (!Array.isArray(read.precedents) || read.precedents.some((one) => typeof one !== "string"))) {
    throw new Error("the profile's precedents are not a list of names");
  }
  if (read.modules !== undefined && (!Array.isArray(read.modules) || read.modules.some((one) => typeof one !== "string"))) {
    throw new Error("the profile's modules are not a list of names");
  }
  const start = read.start ?? {};
  for (const key of Object.keys(start)) {
    if (key !== "set" && key !== "iterations") throw new Error(`the profile's start has ${JSON.stringify(key)}, which it cannot say`);
  }
  if (start.set !== undefined && start.set !== null && typeof start.set !== "string") throw new Error("the profile's starting set is not a name");
  const iterations = start.iterations === undefined ? ITERATIONS : start.iterations;
  if (iterations !== null && (!Number.isInteger(iterations) || iterations < 1 || iterations > 10000)) {
    throw new Error("the profile's iterations are not a whole number from 1 to 10000, nor null for the clock");
  }
  let manifest;
  if (read.manifest !== undefined) {
    const { url, sha256, ...more } = read.manifest ?? {};
    if (Object.keys(more).length) throw new Error("the profile's manifest says more than an address and a hash");
    let parsed;
    try {
      parsed = new URL(url);
    } catch {
      throw new Error("the profile's manifest has no address");
    }
    if (parsed.protocol !== "https:" && parsed.protocol !== "http:") throw new Error("the profile's manifest is not at a web address");
    if (!/^[0-9a-f]{64}$/.test(sha256 ?? "")) throw new Error("the profile's manifest has no sha256");
    manifest = { url: parsed.href, sha256 };
  }
  return JSON.parse(canonical({ sets: read.sets, catalogues: read.catalogues, precedents: read.precedents, modules: read.modules, start: { set: start.set ?? null, iterations }, manifest }));
}

const toBase64Url = (text) => {
  let binary = "";
  for (const byte of new TextEncoder().encode(text)) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
};
const fromBase64Url = (text) => {
  const binary = atob(text.replace(/-/g, "+").replace(/_/g, "/"));
  return new TextDecoder().decode(Uint8Array.from(binary, (one) => one.charCodeAt(0)));
};

// The fragment for a profile, with its `#`.
export const toFragment = (profile) => `#profile=${toBase64Url(canonical(profile))}`;

// The profile a fragment carries, or null when it carries none (it is then
// the application's place, or empty). A fragment that says `profile=` and
// does not hold one is an error to show, not a bare visit.
export function fromFragment(fragment) {
  const found = /^#?profile=([A-Za-z0-9_-]*)$/.exec(fragment ?? "");
  if (!found) return null;
  let text;
  try {
    text = fromBase64Url(found[1]);
  } catch {
    throw new Error("the link's profile is not base64");
  }
  return readProfile(text);
}

const ofKind = (kind) => (manifest) =>
  Object.entries(manifest.datasets ?? {}).filter(([, one]) => one.kind === kind).map(([name, one]) => ({ name, ...one }));
const templateSets = ofKind("template_set");
const catalogues = ofKind("catalogue");
const precedents = ofKind("precedents");
const modules = ofKind("module");
// The precedent counts a profile means when it names none: the ones anybody
// may use. The others are large or of unstated terms, and are asked for.
const openPrecedents = (manifest) => precedents(manifest).filter((one) => one.tier === "open").map((one) => one.name);

// What a bare visit starts with: the template sets anybody may use, every
// catalogue of buyables the manifest has, and the precedent counts anybody
// may use. No module with data of its own: each is a download a search does
// not need, and is asked for.
export function defaultProfile(manifest) {
  const open = templateSets(manifest).filter((one) => one.tier === "open").map((one) => one.name);
  return JSON.parse(canonical({
    sets: open,
    catalogues: catalogues(manifest).map((one) => one.name),
    precedents: openPrecedents(manifest),
    start: { set: open[0] ?? null, iterations: null },
  }));
}

// A profile held against the manifest it will be built from: the sets and
// catalogues the manifest does not have are dropped and named, and the
// starting set is one of those left. A profile that names no catalogues
// means all of them, and one that names no precedent counts means the ones
// anybody may use; each is given them here, so that what is approved always
// says which. `{ profile, dropped }`.
export function against(profile, manifest) {
  const have = new Set(templateSets(manifest).map((one) => one.name));
  const sets = profile.sets.filter((name) => have.has(name));
  const sold = catalogues(manifest).map((one) => one.name);
  const chosen = profile.catalogues ? profile.catalogues.filter((name) => sold.includes(name)) : sold;
  const counted = precedents(manifest).map((one) => one.name);
  const counts = profile.precedents ? profile.precedents.filter((name) => counted.includes(name)) : openPrecedents(manifest);
  const here = modules(manifest).map((one) => one.name);
  const asked = (profile.modules ?? []).filter((name) => here.includes(name));
  const dropped = [
    ...profile.sets.filter((name) => !have.has(name)),
    ...(profile.catalogues ?? []).filter((name) => !sold.includes(name)),
    ...(profile.precedents ?? []).filter((name) => !counted.includes(name)),
    ...(profile.modules ?? []).filter((name) => !here.includes(name)),
  ];
  const set = sets.includes(profile.start.set) ? profile.start.set : sets[0] ?? null;
  return { profile: JSON.parse(canonical({ ...profile, sets, catalogues: chosen, precedents: counts, modules: asked, start: { ...profile.start, set } })), dropped };
}

// The files a profile needs from a manifest: the template sets, the
// catalogues, the precedent counts and the modules it names, and every
// dataset of another kind.
// `[{ dataset, path, size }]`.
export function filesOf(profile, manifest) {
  const out = [];
  for (const [name, one] of Object.entries(manifest.datasets ?? {})) {
    if (one.kind === "template_set" && !profile.sets.includes(name)) continue;
    if (one.kind === "catalogue" && profile.catalogues && !profile.catalogues.includes(name)) continue;
    if (one.kind === "precedents" && !(profile.precedents ?? openPrecedents(manifest)).includes(name)) continue;
    if (one.kind === "module" && !(profile.modules ?? []).includes(name)) continue;
    for (const path of one.files ?? []) out.push({ dataset: name, path, size: manifest.files[path].size });
  }
  return out;
}
