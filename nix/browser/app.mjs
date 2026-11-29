// The candidate running in a tab: WASM chemistry, WASM module, ONNX Runtime
// Web. Nothing is asked of the host but static files.
// The CPU-WASM-only bundle: ort.min.mjs pulls in the WebGPU/jsep
// artifact, which is twice the size and not what this measures.
import * as ort from "./ort/ort.wasm.min.mjs";
import createChemModule from "./chem/chem.mjs";
import * as templRel from "./module/template_relevance/template_relevance.js";
import { makeCandidate, digestInput, parseCorpus } from "./pipeline.mjs";

const out = document.getElementById("log");
const results = document.getElementById("results");
const say = (line) => {
  out.textContent += `${line}\n`;
  out.scrollTop = out.scrollHeight;
};

const timed = async (what, f) => {
  const started = performance.now();
  const value = await f();
  const ms = Math.round(performance.now() - started);
  say(`${what}: ${ms} ms`);
  return { value, ms };
};

// Chrome only, and only an indication, but the question "does this fit in a
// tab" deserves some answer.
const heapMB = () =>
  performance.memory
    ? Math.round(performance.memory.usedJSHeapSize / 1e6)
    : null;

// Every execution provider is named explicitly: ONNX Runtime Web falls back to
// CPU silently when the list is left to chance, and a silent fallback would
// make a speed measurement meaningless.
// Absolute: a relative path here is resolved against the bundle's own URL.
ort.env.wasm.wasmPaths = "/ort/";
ort.env.wasm.numThreads = 1;      // no SharedArrayBuffer, so no COOP/COEP needed
ort.env.logLevel = "warning";

let candidate;
let session;
let meta;

async function boot() {
  say(`ONNX Runtime Web ${ort.env.versions.common}`);

  const chem = (await timed("chemistry module", () => createChemModule())).value;
  say(`  RDKit ${chem.rdkitVersion()}`);
  window.__rdkit = chem.rdkitVersion();

  await timed("template relevance module", () => templRel.default());

  meta = (
    await timed("model metadata", async () => (await fetch("./model/meta.json")).json())
  ).value;

  session = (
    await timed("ONNX session (157 MB graph)", () =>
      ort.InferenceSession.create("./model/model.onnx", {
        executionProviders: ["wasm"],
        graphOptimizationLevel: "all",
      })
    )
  ).value;

  const templatesText = (
    await timed("templates.jsonl", async () => (await fetch("./model/templates.jsonl")).text())
  ).value;

  candidate = (
    await timed("template set", () =>
      makeCandidate({
        chem,
        templRel,
        templatesText,
        meta,
        logitsFor: async (canonical, bits) => {
          const input = new Float32Array(meta.fp_size);
          for (const bit of bits) input[bit] = 1;
          const { logits } = await session.run({
            fingerprint: new ort.Tensor("float32", input, [1, meta.fp_size]),
          });
          return logits.data;
        },
      })
    )
  ).value;

  say(`${candidate.templateCount} templates loaded`);
  // This page is a measurement instrument as much as a demonstration; a
  // harness comparing backends needs the session itself, not only answers.
  window.__internals = { chem, session, meta, ort };
  const heap = heapMB();
  say(`ready${heap === null ? "" : `, JS heap ${heap} MB`}`);
  document.getElementById("one").disabled = false;
  document.getElementById("corpus").disabled = false;
}

async function runOne() {
  const smiles = document.getElementById("smiles").value.trim();
  if (!smiles) return;
  const result = await candidate.run(smiles);
  if (result.error) {
    say(`${smiles}: ${result.error}`);
    return;
  }
  say(
    `${smiles}: ${result.templates.length} templates, ${result.precursors} precursors, ` +
      `${Math.round(result.ms.total)} ms ` +
      `(fingerprint ${result.ms.fingerprint.toFixed(1)}, ` +
      `inference ${result.ms.inference.toFixed(1)}, ` +
      `templates ${result.ms.templates.toFixed(1)})`
  );
  results.textContent = JSON.stringify(result, null, 2);
  window.__result = result;
}

const sha256 = async (text) => {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
};

async function runCorpus() {
  const corpus = parseCorpus(await (await fetch("./corpus.txt")).text());
  say(`running ${corpus.length} molecules...`);
  const cases = [];
  const times = [];
  const started = performance.now();
  for (const smiles of corpus) {
    const result = await candidate.run(smiles);
    times.push(result.ms?.total ?? 0);
    cases.push({
      smiles,
      canonical: result.canonical,
      bits: result.bits ?? 0,
      templates: result.templates?.length ?? 0,
      precursors: result.precursors ?? 0,
      ranks: (result.ranks ?? []).join(","),
      sha: await sha256(digestInput(result)),
    });
  }
  const sorted = [...times].sort((a, b) => a - b);
  const digest = {
    rdkit_version: window.__rdkit,
    ort_version: ort.env.versions.common,
    cases,
  };
  const heap = heapMB();
  say(
    `done in ${Math.round(performance.now() - started)} ms; ` +
      `median ${Math.round(sorted[sorted.length >> 1])} ms, ` +
      `max ${Math.round(sorted[sorted.length - 1])} ms` +
      (heap === null ? "" : `, JS heap ${heap} MB`)
  );
  say(`corpus digest: ${await sha256(JSON.stringify(cases))}`);
  results.textContent = JSON.stringify(digest, null, 2);
  // For a harness to pull out of the page, and for the server to keep.
  window.__digest = digest;
  try {
    const where = await (
      await fetch("/digest", { method: "POST", body: JSON.stringify(digest, null, 2) })
    ).text();
    say(`digest written to ${where}`);
  } catch (error) {
    say(`could not post the digest: ${error}`);
  }
  return digest;
}

document.getElementById("one").addEventListener("click", runOne);
document.getElementById("corpus").addEventListener("click", runCorpus);

// The same corpus run the button does, callable by a machine. A headless
// runner drives the page through this rather than synthesising a click and
// guessing when it finished: the promise resolves with the digest itself.
window.__runCorpus = runCorpus;

boot().then(
  () => {
    window.__ready = true;
  },
  (error) => {
    say(`FAILED: ${error}`);
    window.__error = String(error);
  }
);
