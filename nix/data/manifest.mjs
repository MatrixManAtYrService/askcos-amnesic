// Cut files into hash-named chunks and write the manifest that lists them.
//
//   node manifest.mjs part <spec.json> <out>
//       one dataset: `<out>/part.json` and `<out>/chunks/<sha256>`.
//       spec: { name, kind, licence, tier, derived_from, memory,
//               files: { "served/path": "/file/on/disk" } }
//   node manifest.mjs join <out> <sources.json> <part dir> ...
//       `<out>/manifest.json` over every part, and `<out>/chunks/` linking
//       to theirs. sources.json is a list of addresses, relative ones
//       against wherever the manifest will be served.
//   node manifest.mjs lay <manifest.json> <out> served/path=file ...
//       the same manifest with some files replaced: `<out>/manifest.json`
//       and `<out>/chunks/` for the replaced files only. How a run hands a
//       page a catalogue of its own: as data it names, not as a file laid
//       over another.
//
//   node manifest.mjs sources <manifest.json> <out.json> <address> ...
//       the same manifest saying its chunks are somewhere else.
//
// A file is read a chunk at a time, so a gigabyte is never held.
import { closeSync, mkdirSync, openSync, readFileSync, readSync, readdirSync, statSync, symlinkSync, writeFileSync }
  from "node:fs";
import { dirname, join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const here = dirname(new URL(import.meta.url).pathname);
// Beside this file in a build, two directories up in the repository.
const dataModule = [join(here, "data.mjs"), join(here, "../../amnesic/data.mjs")].find((one) => {
  try {
    return statSync(one).isFile();
  } catch {
    return false;
  }
});
const { CHUNK, FORMAT, VERSION, fileIdentity, readManifest } = await import(pathToFileURL(dataModule).href);
const { sha256 } = await import(pathToFileURL(join(dirname(dataModule), "digest.mjs")).href);

async function cut(file, chunksDir) {
  const size = statSync(file).size;
  const fd = openSync(file, "r");
  const chunks = [];
  try {
    for (let at = 0; at < size || at === 0; at += CHUNK) {
      const piece = Buffer.alloc(Math.min(CHUNK, size - at));
      let read = 0;
      while (read < piece.length) read += readSync(fd, piece, read, piece.length - read, at + read);
      const hash = await sha256(piece);
      writeFileSync(join(chunksDir, hash), piece);
      chunks.push({ sha256: hash, size: piece.length });
      if (size === 0) break;
    }
  } finally {
    closeSync(fd);
  }
  return { size, sha256: await fileIdentity(chunks), chunks };
}

const [mode, ...args] = process.argv.slice(2);

if (mode === "part") {
  const [specPath, out] = args;
  const spec = JSON.parse(readFileSync(specPath, "utf8"));
  mkdirSync(join(out, "chunks"), { recursive: true });
  const files = {};
  for (const [served, file] of Object.entries(spec.files)) files[served] = await cut(file, join(out, "chunks"));
  const { files: _, name, ...said } = spec;
  const download = Object.values(files).reduce((total, one) => total + one.size, 0);
  writeFileSync(
    join(out, "part.json"),
    JSON.stringify({ name, dataset: { ...said, download, files: Object.keys(files) }, files }, null, 1)
  );
} else if (mode === "join") {
  const [out, sourcesPath, ...parts] = args;
  mkdirSync(join(out, "chunks"), { recursive: true });
  const manifest = {
    format: FORMAT,
    version: VERSION,
    sources: JSON.parse(readFileSync(sourcesPath, "utf8")),
    datasets: {},
    files: {},
  };
  const linked = new Set();
  for (const part of parts) {
    const { name, dataset, files } = JSON.parse(readFileSync(join(part, "part.json"), "utf8"));
    manifest.datasets[name] = dataset;
    Object.assign(manifest.files, files);
    for (const chunk of readdirSync(join(part, "chunks"))) {
      if (linked.has(chunk)) continue;
      linked.add(chunk);
      symlinkSync(resolve(part, "chunks", chunk), join(out, "chunks", chunk));
    }
  }
  const text = JSON.stringify(manifest, null, 1);
  await readManifest(text);
  writeFileSync(join(out, "manifest.json"), text);
} else if (mode === "lay") {
  const [manifestPath, out, ...pairs] = args;
  const manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
  mkdirSync(join(out, "chunks"), { recursive: true });
  for (const pair of pairs) {
    const at = pair.indexOf("=");
    const served = pair.slice(0, at);
    if (at < 1 || !manifest.files[served]) {
      console.error(`manifest: ${served || pair} is not a file of ${manifestPath}`);
      process.exit(2);
    }
    manifest.files[served] = await cut(resolve(pair.slice(at + 1)), join(out, "chunks"));
  }
  for (const dataset of Object.values(manifest.datasets)) {
    dataset.download = dataset.files.reduce((total, path) => total + manifest.files[path].size, 0);
  }
  const text = JSON.stringify(manifest, null, 1);
  await readManifest(text);
  writeFileSync(join(out, "manifest.json"), text);
} else if (mode === "sources") {
  const [manifestPath, out, ...sources] = args;
  const manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
  writeFileSync(out, JSON.stringify({ ...manifest, sources }, null, 1));
} else {
  console.error("usage: manifest.mjs part|join|lay|sources ...   (see the head of the file)");
  process.exit(2);
}
