// The pricer in a tab: DuckDB-WASM in a worker, the Parquet catalogue over
// HTTP, and `modules/pricer` deciding what the rows mean.
//
// This is the arm that finishes the pricer's claim. Everything up to it ran
// under node: the engine through the blocking API, the extension found under
// HOME, the catalogue read off a local disk. A tab is a different place in all
// three ways at once --
//
//   * the async API, which runs the engine in a worker and hands back promises
//     rather than rows;
//   * no HOME, so the extension has to be installed from a repository, which
//     here is the page's own static host;
//   * the catalogue arrives as 5.42 MB over HTTP and is registered as a
//     buffer, which the node runner already does on purpose so that this
//     change is only about where the bytes came from.
//
// What does not change is the SQL and the rules: `catalogue.mjs` is the same
// file the node runner imports, and `modules/pricer` is the same crate. That
// is the whole point of the arm -- if the answers differ, the difference is in
// one of the three things above and nowhere else.
import * as duckdb from "./duckdb/duckdb.mjs";
import * as pricer from "./module/pricer/pricer.js";
import { CATALOGUE, casesFor, openParquet } from "./catalogue.mjs";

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

const heapMB = () =>
  performance.memory ? Math.round(performance.memory.usedJSHeapSize / 1e6) : null;

let query;
let scalar;
let catalogueBytes = 0;
let catalogueRows = null;
const ms = {};

/// Bytes, said the way the number deserves: a fixture is six rows and the real
/// catalogue is 5.42 MB, and "0.00 MB" is not an answer about either.
const sized = (bytes) =>
  bytes < 1e6 ? `${bytes} bytes` : `${(bytes / 1e6).toFixed(2)} MB`;

async function boot() {
  // A classic worker from the page's own origin. duckdb-wasm's `selectBundle`
  // would pick a build by feature detection and fetch it from a CDN; this page
  // ships one build, the `eh` one, so the choice is already made and pinned.
  //
  // The engine's URL is made absolute first, and that is not decoration: the
  // worker fetches it, so a relative path is resolved against
  // `/duckdb/duckdb-worker.js` and asks the host for
  // `/duckdb/duckdb/duckdb.wasm`. The 404 does not reject -- the page simply
  // never becomes ready -- so the only sign is a line in the server's log.
  const engine = await timed("DuckDB-WASM (34 MB engine)", async () => {
    const worker = new Worker(new URL("./duckdb/duckdb-worker.js", location.href));
    const db = new duckdb.AsyncDuckDB(new duckdb.ConsoleLogger(duckdb.LogLevel.WARNING), worker);
    await db.instantiate(new URL("./duckdb/duckdb.wasm", location.href).href);
    return db;
  });
  const db = engine.value;
  ms.engine = engine.ms;

  const conn = await db.connect();
  query = async (sql) => {
    const table = await conn.query(sql);
    const rows = [];
    for (const row of table) {
      rows.push({
        smiles: String(row.smiles),
        ppg: Number(row.ppg),
        source: row.source === null || row.source === undefined ? null : String(row.source),
      });
    }
    return rows;
  };

  /// One value, converted by nothing. `query` above answers with catalogue
  /// rows and only those three columns, which is what `catalogue.mjs` wants
  /// and useless for a count -- so a count asks through here instead of
  /// quietly coming back undefined.
  scalar = async (sql) => {
    const [first] = (await conn.query(sql)).toArray();
    const value = first?.[Object.keys(first.toJSON())[0]];
    return typeof value === "bigint" ? Number(value) : value;
  };

  // The repository is a directory this page's host serves, holding the same
  // pinned file the node arm finds under HOME. Autoinstall and autoload are
  // off in `openParquet`, so this `INSTALL` is the only fetch that can happen
  // and extensions.duckdb.org is never reached.
  const repository = new URL("./duckdb-extensions", location.href).href;
  await timed("parquet extension (3 MB, from this host)", () =>
    openParquet(query, repository)
  );

  const file = await timed("catalogue.parquet", async () => {
    const response = await fetch("./catalogue.parquet");
    if (!response.ok) throw new Error(`catalogue.parquet: ${response.status}`);
    return new Uint8Array(await response.arrayBuffer());
  });
  catalogueBytes = file.value.length;
  ms.catalogue = file.ms;
  // Registered as a buffer under the same name the SQL uses, which is why the
  // SQL is identical here and under node.
  await db.registerFileBuffer(CATALOGUE, file.value);
  say(`  ${sized(catalogueBytes)}`);

  await timed("pricer module", () => pricer.default());

  // Counted, and carried out with the answers: the catalogue claim is about
  // the file the tab actually downloaded, and a run comparing arms should not
  // have to take the row count on trust from the arm that built the file.
  catalogueRows = await scalar(`SELECT count(*) FROM read_parquet('${CATALOGUE}')`);
  say(`catalogue holds ${catalogueRows} rows`);

  const heap = heapMB();
  say(`ready${heap === null ? "" : `, JS heap ${heap} MB`}`);
  for (const id of ["one", "corpus"]) document.getElementById(id).disabled = false;
}

/// Every molecule in the corpus, answered in the order it was asked.
///
/// One batch and one query, as the node arm does: a scan of the catalogue
/// costs the same whether it answers one molecule or a thousand.
async function answersFor(molecules) {
  const askedAt = performance.now();
  const cases = await casesFor(query, molecules);
  ms.query = Math.round(performance.now() - askedAt);
  const pricedAt = performance.now();
  const answered = JSON.parse(pricer.priced(JSON.stringify({ cases })));
  ms.rules = Math.round(performance.now() - pricedAt);
  if (answered.answers.length !== molecules.length) {
    throw new Error(
      `asked about ${molecules.length} molecule(s) and got ${answered.answers.length}`
    );
  }
  return answered.answers;
}

async function runOne() {
  const smiles = document.getElementById("smiles").value.trim();
  const [answer] = await answersFor([smiles]);
  say(
    `${smiles || "(the empty molecule)"}: ` +
      (answer.buyable ? `${answer.ppg} from ${answer.source ?? "?"}` : "not purchasable") +
      ` (${answer.rows} row(s), query ${ms.query} ms)` +
      (answer.tie ? ", on a tie" : "") +
      (answer.unreadable ? ", and a row upstream would refuse" : "")
  );
  results.textContent = JSON.stringify(answer, null, 2);
}

/// The whole corpus, and the object a driver takes away.
///
/// The answers are exactly what `nix/pricer/run.mjs` writes, one per molecule
/// in order, so the comparison reads both arms with one reader.
async function runCorpus() {
  const text = await (await fetch("./pricer-corpus.txt")).text();
  const molecules = text
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line !== "" && !line.startsWith("#"));
  say(`asking about ${molecules.length} molecule(s)...`);

  const started = performance.now();
  const answers = await answersFor(molecules);
  const total = Math.round(performance.now() - started);

  const found = answers.filter((a) => a.buyable).length;
  const rows = answers.reduce((n, a) => n + a.rows, 0);
  const heap = heapMB();
  say(
    `${answers.length} molecule(s), ${found} purchasable, ${rows} row(s) matched in ${total} ms ` +
      `(query ${ms.query} ms, rules ${ms.rules} ms)` +
      (heap === null ? "" : `, JS heap ${heap} MB`)
  );

  const answered = {
    duckdb_version: duckdb.PACKAGE_VERSION ?? null,
    catalogue_bytes: catalogueBytes,
    catalogue_rows: catalogueRows,
    ms: { ...ms, total },
    answers,
  };
  results.textContent = JSON.stringify(answered, null, 2);
  window.__pricerAnswers = answered;
  return answered;
}

document.getElementById("one").addEventListener("click", runOne);
document.getElementById("corpus").addEventListener("click", runCorpus);

// What the headless driver calls, for the same reason the retro page has one:
// the promise resolves with the answers, so nothing has to synthesise a click
// and then guess when the run finished.
window.__runPricer = runCorpus;

boot().then(
  () => {
    window.__pricerReady = true;
  },
  (error) => {
    say(`FAILED: ${error}`);
    // The same name the retro page uses, because the driver watches for it.
    window.__error = String(error?.stack ?? error);
  }
);
