// The catalogue side of the pricer: the SQL, and the rows it comes back with.
//
// This file knows nothing about where the engine runs. It is handed a `query`
// function that takes SQL and returns rows, so the same code serves the
// blocking DuckDB API under node and the async one in a worker in the page.
// That is the whole reason it is a file of its own: PLAN.md's phase 3 chose one
// engine for uniformity's sake, and a second copy of the SQL would give that
// back immediately.
//
// Everything here is `async` and every `query` is awaited, including under
// node where the blocking API returns rows directly: `await` on a plain value
// is free, and paying that is cheaper than two copies of the SQL that drift.
//
// What the rules are lives in `modules/pricer`, not here. This file's job ends
// when the rows are in hand.

/// The columns the pricer answers with, which are also the only columns the
/// file the page downloads carries: 5.42 MB for all 739,719 rows.
export const ANSWER_COLUMNS = ["smiles", "ppg", "source"];

/// The name the catalogue is registered under inside DuckDB. A name rather
/// than a path, because in the page the file arrives as bytes from a fetch and
/// is registered as a buffer; node registers the same name for a file it read
/// off disk, so the SQL is identical in both.
export const CATALOGUE = "buyables.parquet";

/// Make `read_parquet` available, and make sure nothing reaches the network.
///
/// At duckdb-wasm 1.32.0 parquet is an extension rather than part of the
/// engine, and the default behaviour is to fetch it from
/// extensions.duckdb.org on first use. Two reasons that is not acceptable
/// here: this repository pins its inputs, and the machine the comparison runs
/// on has no egress of its own, so the first query would fail with an
/// extension error and nothing would say why.
///
/// So autoinstall and autoload go **off first**, which turns a missing
/// extension into an error on the `LOAD` rather than a download. Nothing is
/// ever loaded implicitly, in either place.
///
/// Where the extension comes from is the one thing the two differ about, and
/// `repository` is that difference spelled out:
///
///   node    `repository === null`. HOME points at a tree holding the pinned
///           file (`nix/duckdb`), which DuckDB searches before the network,
///           so `LOAD parquet` finds it with no install step at all.
///   a page   a URL on the page's own origin. A browser has no HOME, so the
///           extension has to be installed from somewhere; `INSTALL` is
///           explicit and the repository is the static host that served the
///           page, which keeps the file as pinned as it is under node.
export async function openParquet(query, repository = null) {
  await query("SET autoinstall_known_extensions=false");
  await query("SET autoload_known_extensions=false");
  try {
    if (repository !== null) {
      await query(`SET custom_extension_repository=${quoted(repository)}`);
      await query("INSTALL parquet");
    }
    await query("LOAD parquet");
  } catch (error) {
    // DuckDB's own message names a path and a repository, which is accurate
    // and says nothing about why this build refuses to fetch. Both halves are
    // worth having, so the original is kept.
    throw new Error(
      "the pinned parquet extension was not found, and this build will not " +
        "fetch one from extensions.duckdb.org: see nix/duckdb for where it is " +
        (repository === null
          ? "meant to be under HOME, and note that a machine whose VM has no " +
            "egress needs extensions.duckdb.org on its outbound allowlist to " +
            "build it in the first place"
          : `meant to be served from, which here is ${repository}`) +
        ". DuckDB said: " +
        String(error?.message ?? error)
    );
  }
}

/// The catalogue as a table: one registered file, or several read as one.
/// A page whose visitor chose among vendors registers a file a vendor
/// (`web/runtime/worker.mjs`) and names them here; everything else has the
/// one file, and `read_parquet` of a list of one is that file.
export const tableOf = (files = [CATALOGUE]) => `read_parquet([${files.map(quoted).join(", ")}])`;

/// A SQL string literal. SMILES have no quotes in them, and escaping is still
/// cheaper than finding out that one does.
const quoted = (text) => `'${String(text).replaceAll("'", "''")}'`;

/// How many molecules go into one `IN` list.
///
/// The lookups are batched because the page's reference-data rule is that they
/// are: a scan of the catalogue costs the same whether it answers one molecule
/// or a thousand, so asking one at a time multiplies the scan by the corpus.
/// The chunk exists only to keep a single statement from growing unboundedly
/// long on a bulk corpus.
export const CHUNK = 1000;

/// Every row matching any of `molecules`, grouped by molecule.
///
/// Returns a `Map` from SMILES to its rows **in the order the engine produced
/// them**, which is what upstream's unsorted `find` hands its `min`. No
/// `ORDER BY`: a sort would decide ties deterministically, and deciding them
/// differently from Mongo is not an improvement over not deciding them. The
/// comparison excludes `source` for a tied molecule on every arm alike, so
/// nothing claimed here rests on this order.
///
/// A molecule nothing matched gets an empty list rather than no entry, because
/// "nobody sells it" is an answer and a missing key is a question.
export async function rowsFor(query, molecules, sources = null, files = [CATALOGUE]) {
  const found = new Map(molecules.map((smiles) => [smiles, []]));
  if (molecules.length === 0) return found;
  // `source == []` short-circuits upstream before Mongo is touched, and the
  // crate does the same before the catalogue is asked. Mirrored here so a
  // caller that reaches this function first does not pay for a scan whose
  // every row is about to be discarded.
  if (sources !== null && sources.length === 0) return found;
  // No catalogue chosen: nothing is sold, and there is no file to scan.
  if (files.length === 0) return found;

  const filter =
    sources === null ? "" : ` AND source IN (${sources.map(quoted).join(", ")})`;

  for (let at = 0; at < molecules.length; at += CHUNK) {
    const chunk = molecules.slice(at, at + CHUNK);
    const sql =
      `SELECT ${ANSWER_COLUMNS.join(", ")} FROM ${tableOf(files)} ` +
      `WHERE smiles IN (${chunk.map(quoted).join(", ")})${filter}`;
    for (const row of await query(sql)) {
      // A molecule asked about twice is one entry, and the duplicate does not
      // get its own rows: upstream would have looked it up twice and got the
      // same answer.
      const rows = found.get(row.smiles);
      if (rows !== undefined) rows.push(row);
    }
  }
  return found;
}

/// The cases a batch of molecules becomes, in the order they were asked.
export async function casesFor(query, molecules, sources = null, files = [CATALOGUE]) {
  const rows = await rowsFor(query, molecules, sources, files);
  return molecules.map((smiles) => ({ smiles, rows: rows.get(smiles) ?? [] }));
}

// -- precedents -----------------------------------------------------------------
// Upstream's historian (`utils/historian.py`, `MongoHistorian.lookup_smiles`):
// how often a chemical is seen as a reactant and as a product, summed over
// its rows in the corpora asked. It is here because it is read by the same
// engine from files registered beside the catalogue's; it has nothing to do
// with a price.
//
// A file's rows are `(k, as_reactant, as_product)`, sorted by `k`, the upper
// 64 bits of the md5 of the chemical's SMILES (`nix/data/default.nix` says
// why). The keys are made by the engine, which has an md5 and a browser does
// not, and then asked for as literals, so that the engine reads only the
// row groups that can hold them.
//
// `plain(sql)` returns rows as plain objects. `molecules` are asked as they
// are written: canonicalising is the caller's. One `{ as_reactant,
// as_product }` a molecule, in order, zero for one no file holds.
export async function countsFor(plain, molecules, files) {
  const zero = () => ({ as_reactant: 0, as_product: 0 });
  if (!files.length || !molecules.length) return molecules.map(zero);
  const unique = [...new Set(molecules)];
  const keyOf = new Map();
  const totals = new Map();
  for (let at = 0; at < unique.length; at += CHUNK) {
    const chunk = unique.slice(at, at + CHUNK);
    const keys = await plain(
      "SELECT i::INTEGER AS i, (('0x' || substr(md5(s), 1, 16))::UBIGINT)::VARCHAR AS k " +
        `FROM (VALUES ${chunk.map((smiles, i) => `(${i}, ${quoted(smiles)})`).join(", ")}) AS q(i, s)`
    );
    for (const row of keys) keyOf.set(chunk[Number(row.i)], String(row.k));
    const rows = await plain(
      "SELECT k::VARCHAR AS k, SUM(as_reactant)::DOUBLE AS as_reactant, SUM(as_product)::DOUBLE AS as_product " +
        `FROM ${tableOf(files)} WHERE k IN (${[...new Set(keys.map((row) => String(row.k)))].join(", ")}) GROUP BY k`
    );
    for (const row of rows) totals.set(String(row.k), { as_reactant: Number(row.as_reactant), as_product: Number(row.as_product) });
  }
  return molecules.map((smiles) => ({ ...(totals.get(keyOf.get(smiles)) ?? zero()) }));
}
