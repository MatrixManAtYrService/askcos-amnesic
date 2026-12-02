// Build-time check of the retro_star runner: the fixture recording, the real
// runner, and the answers the port owes.
//
// usage: node check.mjs <module dir> <runner dir>
//
// What the crate's own tests cannot reach is exactly what this covers: the
// wasm bridge (`retroStarRecorded`), the runner's line-at-a-time reading, and
// the JSON shape the recording has — the format, not the planner. It is also
// the pre-flight the pricer taught this repository to want: a failure of the
// port's arm costs seconds here instead of being found after upstream has
// spent twenty minutes recording.
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [moduleDir, runnerDir] = process.argv.slice(2);
if (!moduleDir || !runnerDir) {
  console.error("usage: node check.mjs <module dir> <runner dir>");
  process.exit(2);
}

const load = (path) => import(pathToFileURL(resolve(path)).href);
const { REQUESTS, EXPECTED } = await load(`${runnerDir}/fixture.mjs`);

const work = mkdtempSync(join(tmpdir(), "retro-star-check-"));
const requestsPath = join(work, "searches.jsonl");
writeFileSync(requestsPath, REQUESTS.map((r) => JSON.stringify(r)).join("\n") + "\n");

const answersPath = join(work, "answers.jsonl");
execFileSync(
  process.execPath,
  [resolve(runnerDir, "run.mjs"), moduleDir, requestsPath, answersPath],
  { stdio: ["ignore", "inherit", "inherit"] }
);

const answers = readFileSync(answersPath, "utf8")
  .split("\n")
  .filter((line) => line !== "")
  .map((line) => JSON.parse(line));

let failures = 0;
const check = (name, got, want) => {
  if (JSON.stringify(got) !== JSON.stringify(want)) {
    failures += 1;
    console.log(`FAIL ${name}\n  got  ${JSON.stringify(got)}\n  want ${JSON.stringify(want)}`);
  }
};

check("one answer per request, in order", answers.length, EXPECTED.length);

/** A route as the set of its reaction SMILES: how `trees.py` reads one. */
const reactionsOf = (links, uuid2smiles) =>
  [
    ...new Set(
      links
        .map((link) => uuid2smiles[link.target] ?? link.target)
        .filter((smiles) => smiles.includes(">>"))
    ),
  ].sort();

answers.forEach((answer, position) => {
  const want = EXPECTED[position];
  const where = `search ${position + 1}`;
  check(`${where}: what kind of answer`, answer.outcome, want.outcome);
  if (want.outcome === "incomplete") {
    check(`${where}: what the recording was short of`, answer.missing, want.missing);
    return;
  }
  if (want.outcome === "refused") {
    check(`${where}: why it was refused`, answer.why, want.why);
    return;
  }

  const uds = answer.payload?.uds ?? {};
  const stats = answer.payload?.stats ?? {};
  check(
    `${where}: the counts the caller is told`,
    {
      total_iterations: stats.total_iterations,
      total_chemicals: stats.total_chemicals,
      total_reactions: stats.total_reactions,
      total_templates: stats.total_templates,
      total_paths: stats.total_paths,
    },
    want.stats
  );
  check(`${where}: how many edges the graph has`, (uds.graph ?? []).length, want.edges);
  check(`${where}: what the expander was asked, in order`, answer.asked, want.asked);

  const routes = (uds.pathways ?? [])
    .map((links) => reactionsOf(links, uds.uuid2smiles ?? {}))
    .sort();
  check(`${where}: the routes, as their reactions`, routes, want.routes);

  // Which chemicals the search stopped at. Read off the nodes rather than the
  // options, because `is_terminal`'s `buyable()` is an `or` and a list cannot
  // stop a price: `trees.py`'s `terminated_by` learned that the hard way in
  // run 35.
  const terminal = Object.entries(uds.node_dict ?? {})
    .filter(([, node]) => node.terminal === true)
    .map(([smiles]) => smiles)
    .sort();
  check(`${where}: which chemicals ended the search`, terminal, want.terminal);

  // A reaction node carries no price and no `terminal`; a chemical node
  // carries both. `trees.py`'s `Node` reads exactly that, and a port that
  // filled either in would answer a question upstream leaves open.
  for (const [smiles, node] of Object.entries(uds.node_dict ?? {})) {
    if (smiles.includes(">>")) {
      check(`${where}: ${smiles} has no terminal flag`, node.terminal ?? null, null);
      check(`${where}: ${smiles} has no price`, node.purchase_price ?? null, null);
    } else {
      check(`${where}: ${smiles} has a price`, typeof node.purchase_price, "number");
      check(`${where}: ${smiles} has a terminal flag`, typeof node.terminal, "boolean");
    }
  }

  // The target is found among a route's nodes by upstream's NIL uuid, which
  // is the one label that is not opaque.
  if (want.routes.length) {
    check(
      `${where}: the target carries the NIL uuid`,
      (uds.uuid2smiles ?? {})["00000000-0000-0000-0000-000000000000"],
      answer.target
    );
  }

  if (want.numbers) {
    const node = (uds.node_dict ?? {})[want.numbers.reaction] ?? {};
    check(
      `${where}: the recorded numbers came back unchanged`,
      {
        reaction: want.numbers.reaction,
        rxn_score_from_model: node.rxn_score_from_model,
        plausibility: node.plausibility,
      },
      want.numbers
    );
  }
});

if (failures) {
  console.log(`${failures} check(s) failed`);
  process.exit(1);
}
console.log(`retro_star: ${answers.length} recorded searches replayed and checked`);
