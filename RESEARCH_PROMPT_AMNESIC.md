# Research prompt: prior art for "amnesic" apps — a server's work done in the browser tab

Today is 2026-12-01. Please research the questions below and report back. I am
about to assemble a working application and, alongside it, extract a small
reusable library, and I want to know who has already tried this, what they
learned the hard way, and which pieces are mature enough to borrow. Prefer
primary sources (repos, docs, issue trackers, specs, design notes, conference
talks, postmortems) over blog summaries. Give links and dates, say plainly
when something is unverified or when you found nothing, and prefer a
discontinued project's own account of why it stopped over anyone's guess.

## Background

### The pattern

I call an app **amnesic** when everything its server used to do happens in
the visitor's browser tab, the host serves only static files, and by default
the tab forgets everything when it closes. The claims I want tested:

- Many apps with server-side components could move those components into the
  tab with little damage to the experience (not all: a chat client with
  nobody on the other end is pointless).
- Static hosting is cheap enough that an operator offering amnesic mode has
  no financial need to extract value from users, and users expose less to the
  operator, so there is less to distrust.
- Amnesic mode is a low-commitment on-ramp: a user who outgrows it already
  knows the app, and a hosted mode is an upgrade rather than a leap.
- Amnesic apps are easier to debug, especially for an AI agent: what were
  service-to-service requests are now function calls in one process the
  browser controls, and a saved state file is reproduction context.

### The concrete case

A browser-only port of ASKCOS (MIT's retrosynthesis planner; upstream is ~35
Python microservices behind a FastAPI gateway, with MongoDB, Celery, RabbitMQ
and Redis, and a Vue frontend). What exists today:

- Each upstream service rewritten in Rust and compiled to a plain
  `wasm-bindgen` module (not WASM components); RDKit compiled with
  Emscripten; models run by ONNX Runtime Web (one graph is 157 MB).
- MongoDB's read-only reference data converted to static Parquet and queried
  by DuckDB-WASM in a worker (largest so far: 740k rows, 5.4 MB).
- The upstream Vue frontend, unmodified except that its single `fetch`
  call site is redirected to an in-page adapter that answers `/api/*`,
  including upstream's submit-then-poll job protocol.
- Every port is checked against the running upstream service by a separate
  verification framework. That part is not the subject of this research.

Not yet built, and what this research should inform:

1. **One browser tab, several in-page "tabs".** The app itself; an *amnesic*
   panel for what the amnesic use case needs and the app never had (save/load
   state, datasets, cache); and a *debug* panel showing the simulated server
   side — every call between the in-page "services". They must be children of
   one document, because the loaded WASM, models and workers belong to it.
2. **Mutable state as an overlay on immutable data.** Reads fall through to
   the static Parquet unless the session has mutated that data, in which case
   they read the session's version — a read-through cache, or copy-on-write.
   The overlay is what gets saved to a **state file** and loaded next session.
3. **Later: a browser extension** that notices an amnesic app, finds the
   user's state file (local disk, or a bucket the user points it at), and
   loads and saves it automatically, so static hosting feels like a backend.
4. **Later still: state as a CRDT synced over a social protocol** such as AT
   Protocol, so the user's own PDS carries app state and the marginal cost of
   another app is storage and bandwidth, not a bespoke backend.
5. **A reusable library** — call it `amnesic` — that the browser-side app
   depends on alongside DuckDB-WASM, so every amnesic app has the same
   panels, the same state-file behaviour and the same debug surface.

## Questions

### 1. Who has moved a server into a tab, and what did they generalise? (highest priority)

- Survey projects that run what was server-side code inside the browser:
  WordPress Playground (PHP + SQLite in WASM behind a service worker),
  Datasette Lite, JupyterLite, Pyodide-based apps (stlite, shinylive, marimo
  WASM), PGlite and database.build, WebContainers, Electric SQL, DuckDB-WASM
  shell apps, Photopea, Observable Framework, and anything else comparable.
- For each: how are requests routed to the in-page server (service worker,
  patched `fetch`, Mock Service Worker, a virtual network stack)? How is state
  kept, exported and restored? What did they find did *not* survive the move
  (auth, background jobs, large data, multi-tab)?
- Did any of them extract a general library or name the pattern? Is there an
  established term I should be using instead of "amnesic" (local-first,
  unhosted, serverless-in-browser, zero-backend, "no-backend")? Does
  "amnesic" collide with an existing project or term?
- Specifically for apps that reuse an *unmodified* frontend against an
  in-page backend: pitfalls with long-running jobs, polling, streaming
  responses, large bodies, and resources the browser fetches by URL (images).

### 2. Overlay state: mutations over an immutable base

- Known designs for copy-on-write or read-through overlays over read-only
  columnar data: DuckDB patterns (an in-memory or attached database
  shadowing Parquet through views; anti-joins for deletes), Delta/Iceberg
  deletion vectors and merge-on-read, LSM tombstones, OverlayFS semantics,
  Dolt, Datomic. Which translate to DuckDB-WASM, and what do they cost per
  read?
- SQLite's session extension (changesets and patchsets) and `sqldiff` as a
  "state file is a diff against a known base" precedent. Is there a DuckDB
  equivalent, or anyone exporting a delta from DuckDB-WASM?
- How should the state file identify the base it applies to (content hash of
  each dataset, app build, schema version), and what do projects do when the
  base has moved under a saved overlay — rebase, refuse, migrate?
- Persisting the overlay inside the browser between explicit saves: OPFS,
  IndexedDB, DuckDB-WASM's OPFS support, SQLite-WASM's OPFS VFS; quotas,
  eviction, and multi-tab locking as of late 2026.

### 3. The state file as a user-facing object

- Applications whose unit of persistence is a file the user holds while the
  app is a web page: Excalidraw, tldraw, draw.io, Photopea, Jupyter
  notebooks, SQLite-as-application-file-format, Automerge documents. What
  format decisions aged well (self-describing, versioned, diffable,
  inspectable with standard tools)? What did users find painful?
- File System Access API status across Chrome, Firefox and Safari in late
  2026: can a page keep a handle and write back to the same file across
  sessions? What is the best available fallback?
- Evidence on whether ordinary users tolerate managing state files at all.

### 4. User-owned storage and the browser-extension idea

- remoteStorage, Unhosted, Solid pods, Hoodie, Blockstack/Gaia, Fission/WNFS,
  Kinto, Dropbox Datastore: each tried "the app is static, the user brings
  the storage". Why did each stall or succeed? What would their authors do
  differently? Is anything from them still maintained and worth adopting
  rather than reinventing (the remoteStorage protocol in particular)?
- Has anyone built a browser extension that supplies per-user state to
  static web apps? How do a page and an extension discover and talk to each
  other safely (`externally_connectable`, content scripts, a
  `navigator`-level provider as wallets do), and what are the security
  lessons from crypto-wallet and password-manager extensions?
- Reading and writing a user's own S3-compatible bucket straight from a page:
  CORS, credential handling, and whether anyone does this without a proxy.

### 5. CRDTs over a social protocol

- Current state of Automerge, Yjs, Loro, cr-sqlite, and CRDT-flavoured
  databases (Evolu, Jazz, Triplit, LiveStore, DXOS, TinyBase). Which can
  represent *tabular* mutations over a large immutable base, as opposed to a
  document?
- AT Protocol as an application-state store, as of late 2026: custom
  lexicons, record and blob size limits, write rate limits, and above all the
  status of **private data** — everything in a repo has been public. Which
  apps keep non-social state in a PDS, and what did they hit?
- Anyone layering a CRDT on atproto records, or on Nostr, Matrix, or
  ActivityPub? What is the sync model — periodic snapshot, op log, both?
- Honest costs: who pays for PDS storage and relay bandwidth when apps store
  megabytes of state, and what have PDS operators said about it?

### 6. Debuggability and reproducibility

- Record-and-replay and deterministic-simulation practice that applies when
  all "services" share one process: FoundationDB/TigerBeetle/Antithesis
  simulation testing, rr and Replay.io, sans-IO design, event sourcing.
  What is the minimum an app must do (inject clock, randomness, and every
  cross-module call) to make a saved recording replay exactly?
- Trace formats worth adopting for in-page service-to-service calls rather
  than inventing: OpenTelemetry in the browser, HAR, Chrome trace events.
  Which viewers could a debug panel embed or export to?
- Any published experience of AI coding agents debugging from such
  recordings or state files, as against server logs.
- Deterministic stopping rules for compute that upstream bounds by wall
  clock: how do browser-hosted engines meter work reproducibly, given that
  WASM fuel is not available in browsers?

### 7. The economic and trust thesis — evidence for and against

- Real cost comparisons between static hosting and an equivalent backend,
  including egress for large assets (hundreds of megabytes of model weights
  per visitor) on common hosts and zero-egress object stores.
- Products that run profitably or sustainably on the static/local model
  (Photopea, Excalidraw, Obsidian, others), how they fund themselves, and
  what they say about why.
- Products that offer both a local/free mode and a hosted mode, and how the
  upgrade path between them works technically and commercially. Does the
  same code run in both places (for example the same WASM modules under a
  server-side runtime such as Wasmtime or Spin)?
- The strongest counter-arguments: where the local-first movement itself
  says this does not work, and what kinds of app it concedes.

### 8. Shape of a reusable library

- Existing libraries that already cover part of what `amnesic` would do
  (panel chrome around a guest app, state export/import, overlay storage,
  call recording): which could be dependencies rather than things to write?
- How comparable toolkits draw the line between library and app, and what
  they regret putting on the wrong side of it.
- Constraints from cross-origin isolation (COOP/COEP, needed for WASM
  threads) on embedding a guest app, on extensions, and on third-party
  storage calls.

## What I want back

For each section:

1. Findings, each with a link and a date.
2. A verdict on each tool or approach: build on it, avoid it, or watch it,
   with the reason.
3. Anything that contradicts or threatens the design in Background.
4. What you could not determine.

Finish with:

- the five findings most likely to change the design, and
- a short list of decisions I should make **now**, while assembling the
  first app, so that the extension, the CRDT sync and the hosted mode stay
  possible later without a rewrite — as against decisions that can safely
  wait.
