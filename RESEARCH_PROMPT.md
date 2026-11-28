# Research prompt: prior art and tooling for a browser-only ASKCOS

Today is 2026-11-27. Please research the questions below and report back. I'm
planning a project and want to know what already exists, what others learned
the hard way, and which tools are mature enough to build on. Prefer primary
sources (repos, docs, issue trackers, papers, release notes) over blog
summaries, give links and dates, and say plainly when something is unverified
or when you found nothing.

## Background

ASKCOS (v2, https://gitlab.com/mlpds_mit/askcosv2) is MIT's open-source
computer-aided synthesis planning suite. It is deployed as about 35 Python
microservices in Docker behind a FastAPI gateway, with MongoDB, Celery,
RabbitMQ, Redis and a Vue frontend. Upstream recommends an x86 server with
32 GB of RAM.

I want a version that runs entirely in a browser tab, served as static files:

- Each upstream service is rewritten in Rust and compiled to a WASM component,
  starting with the retrosynthesis working set: template relevance (a
  feed-forward network over fingerprints, followed by applying reaction
  templates with rdchiral on RDKit), fast filter (a small Keras model),
  SCScore (a small NumPy model), RXNMapper (an ALBERT-based atom mapper),
  one-step expansion, and Monte Carlo tree search.
- Upstream models pin PyTorch 1.12 (served with TorchServe `.mar` archives),
  TensorFlow 2.7 SavedModels, RDKit 2020.09 to 2022.09 and rdchiral_cpp.
  Weights are converted at build time, not retrained.
- MongoDB's read-only reference data (about 19 million chemical records,
  3 million reactions, 740 thousand purchasable compounds, 430 thousand
  reaction templates) becomes Parquet queried by DuckDB-WASM over HTTP range
  requests. Queries are key lookups by SMILES or id, filtered searches, and
  Tanimoto similarity over fingerprints.
- User state lives in memory for the life of the tab. Jobs run in web workers.
  A persistent, exportable cache lets a rehearsed demo replay instantly.
- Everything is built with Nix flakes. Upstream repos are flake inputs, and a
  build-time check runs each upstream service and its WASM replacement on the
  same inputs and compares outputs. The upstream reference runs on an
  x86_64-linux remote builder.
- Later, the remaining modules follow: graph neural networks (chemprop, WLN),
  sequence-to-sequence transformers with beam search, and an image-to-structure
  model (MolScribe).

## Questions

### 1. RDKit and reaction chemistry in WASM (highest priority)

- What does the official RDKit JavaScript/WASM build (MinimalLib, `@rdkit/rdkit`)
  expose today? Specifically: reaction SMARTS, running reactions on reactants,
  stereochemistry and chirality handling, atom-map handling, Morgan
  fingerprints with counts, canonical SMILES. What is missing compared with
  the Python API?
- Has anyone built full RDKit for `wasm32-wasi` or as a WASM component, or
  linked it from Rust targeting WASM (for example via `rdkit-sys` or the
  `rdkit` crate)? What blocked them?
- Is there a port of rdchiral that runs in WASM, or any Rust or C++
  implementation of retrosynthetic template application that does?
- Are there pure-Rust or pure-JS cheminformatics libraries that could apply
  reaction templates with correct stereochemistry? How do they compare with
  RDKit for correctness?
- Does RDKit under Pyodide work for this, and how slow is it?

### 2. Model inference in the browser

- Current maturity of ONNX Runtime Web (WASM and WebGPU backends) and of
  Rust-native options (candle, burn, tract, wonnx or successors) when compiled
  to WASM. Which work inside a WASM component, and which need JS glue?
- Reliable paths for converting PyTorch 1.12 checkpoints, TorchServe `.mar`
  archives and TensorFlow 2.7 SavedModels to something those runtimes load.
  Known pitfalls with old framework versions.
- Experience exporting message-passing graph networks (chemprop v1 and v2)
  and running them in the browser.
- Patterns for autoregressive decoding with beam search in the browser
  (OpenNMT-style transformers), including transformers.js.
- Practical limits: model size, memory (wasm32 4 GB, memory64 status),
  threads, SIMD, load time for weights of several hundred megabytes.

### 3. WASM components in the browser

- State of the component model for browser use as of late 2026: jco,
  wit-bindgen, cargo-component, WASI preview 2 and 3, async, threads.
- Is composing many components in a page practical, or do real projects fall
  back to plain wasm-bindgen modules? What are the costs of crossing
  component boundaries with large buffers?
- How do people combine an Emscripten-built C++ library (like RDKit) with
  Rust components?

### 4. Static reference data

- Best practice for point and batch key lookups with DuckDB-WASM over remote
  Parquet: sort order, row-group size, bloom filters, metadata caching,
  measured latencies per lookup.
- Alternatives designed for key lookups over HTTP range requests (SQLite over
  HTTP ranges, Lance, hash-sharded files, PMTiles-style indexes, others) and
  how they compare.
- Fingerprint similarity search without a server: FPSim2, chemfp, the DuckDB
  RDKit extension, bit-vector index layouts. Anything that runs in a browser?

### 5. Prior art

- Any retrosynthesis or synthesis-planning tool that runs in the browser or
  as WASM (ASKCOS, AiZynthFinder, others).
- Efforts to run ASKCOS on small machines, on ARM, without Docker, or with
  fewer services. Upstream issues or discussions about this.
- Browser-based cheminformatics or scientific ML applications of comparable
  weight, and what their authors report about performance and maintenance.
- Rewrites of Python ML inference services into Rust or WASM in other
  domains, and lessons learned.

### 6. Keeping a rewrite faithful

- Differential or golden-output testing patterns for a rewrite that must
  track an evolving upstream, especially in Nix (derivations that run the
  reference, caching, remote builders, hash-pinned model downloads).
- How projects compare floating-point model outputs across implementations
  and architectures: tolerances, rank-based comparison, handling ties.
- Tools for generating test molecules and reactions (property-based testing
  for SMILES, public benchmark sets).
- Packaging old pinned Python ML stacks in Nix (uv2nix, pixi, conda-based
  approaches) so the upstream reference can run.

### 7. Reusing the upstream frontend

- How does the ASKCOS Vue frontend
  (https://gitlab.com/mlpds_mit/askcosv2/askcos-vue-nginx) call the API? Which
  endpoints does it use for a tree search, how does it poll for results, does
  it have client-side timeouts, and does it gate features on backend status?
- Patterns for serving an unmodified single-page app's `/api/*` calls from
  inside the page (service workers, Mock Service Worker style interception),
  and their pitfalls for long-running jobs and large responses.

### 8. Delivery and storage

- Loading and caching very large assets in browsers: OPFS, Cache API,
  persistent-storage requests, quotas and eviction across Chrome, Firefox and
  Safari.
- Requirements for WASM threads and cross-origin isolation, and the simplest
  reliable way to serve a secure-context site on a conference LAN without
  internet.

### 9. Licensing

- Licences of ASKCOS code, its model weights and its seed data, including the
  Reaxys-, Pistachio- and CAS-derived models and templates. Which may be
  redistributed to browsers, and which may not?

## What I want back

For each section:

1. Findings, each with a link and a date.
2. A verdict on each tool or approach: build on it, avoid it, or watch it,
   with the reason.
3. Anything that contradicts or threatens the plan described in Background.
4. What you could not determine.

Finish with a short list of the five findings most likely to change the plan.
