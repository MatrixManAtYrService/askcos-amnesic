// The catalogue side of the pricer: the SQL, and the rows it comes back with.
//
// This file knows nothing about where the engine runs. It is handed a `query`
// function that takes SQL and returns rows, so the same code serves the
// blocking DuckDB API under node and the async one in a worker in the page.
// That is the whole reason it is a file of its own: PLAN.md's phase 3 chose one
// engine for uniformity's sake, and a second copy of the SQL would give that
// back immediately.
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
/// extension into an error on the `LOAD` rather than a download. Where the
/// extension comes from is the caller's business: under node it is a pinned
/// file in a HOME-shaped tree (`nix/duckdb`), and in the page it will be a
/// file the page itself serves.
export function openParquet(conn) {
  conn.query("SET autoinstall_known_extensions=false");
  conn.query("SET autoload_known_extensions=false");
  try {
    conn.query("LOAD parquet");
  } catch (error) {
    // DuckDB's own message names a path and a repository, which is accurate
    // and says nothing about why this build refuses to fetch. Both halves are
    // worth having, so the original is kept.
    throw new Error(
      "the pinned parquet extension was not found, and this build will not " +
        "fetch one: see nix/duckdb for where it is meant to be, and note that " +
        "a machine whose VM has no egress needs extensions.duckdb.org on its " +
        "outbound allowlist to build it in the first place. DuckDB said: " +
        String(error?.message ?? error)
    );
  }
}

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
export function rowsFor(query, molecules, sources = null) {
  const found = new Map(molecules.map((smiles) => [smiles, []]));
  if (molecules.length === 0) return found;
  // `source == []` short-circuits upstream before Mongo is touched, and the
  // crate does the same before the catalogue is asked. Mirrored here so a
  // caller that reaches this function first does not pay for a scan whose
  // every row is about to be discarded.
  if (sources !== null && sources.length === 0) return found;

  const filter =
    sources === null ? "" : ` AND source IN (${sources.map(quoted).join(", ")})`;

  for (let at = 0; at < molecules.length; at += CHUNK) {
    const chunk = molecules.slice(at, at + CHUNK);
    const sql =
      `SELECT ${ANSWER_COLUMNS.join(", ")} FROM read_parquet(${quoted(CATALOGUE)}) ` +
      `WHERE smiles IN (${chunk.map(quoted).join(", ")})${filter}`;
    for (const row of query(sql)) {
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
export function casesFor(query, molecules, sources = null) {
  const rows = rowsFor(query, molecules, sources);
  return molecules.map((smiles) => ({ smiles, rows: rows.get(smiles) ?? [] }));
}
