// Build-time check of the expand_one runner: the fixture recording, the real
// runner, and the answers the port owes.
//
// usage: node check.mjs <module dir> <runner dir>
//
// What the crate's own 35 tests cannot reach is exactly what this covers: the
// wasm bridge (`expandRecorded`), the runner's line-at-a-time reading, and the
// JSON shape the Python recorder writes — the format, not the arithmetic. It
// is also the pre-flight the pricer taught this repository to want: a failure
// of the port's arm costs seconds here instead of being found after upstream
// has spent half an hour recording.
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

const work = mkdtempSync(join(tmpdir(), "expand-one-check-"));
const requestsPath = join(work, "callees.jsonl");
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

// Only the rejections that fired: `Dropped` serialises every reason, and a
// fixture that listed five zeros for each case would be a fixture about
// serde's defaults.
const fired = (dropped) =>
  Object.fromEntries(Object.entries(dropped ?? {}).filter(([, count]) => count !== 0));

answers.forEach((answer, position) => {
  const want = EXPECTED[position];
  const where = `request ${position + 1}`;
  check(`${where}: what kind of answer`, answer.outcome, want.outcome);
  if (want.outcome === "incomplete") {
    check(`${where}: what the recording was short of`, answer.missing, want.missing);
    return;
  }
  const expansion = answer.expansion ?? {};
  const outcomes = expansion.outcomes ?? [];
  check(
    `${where}: which precursors survived, in rank order`,
    outcomes.map((o) => o.outcome),
    want.precursors
  );
  check(
    `${where}: the retro ranks each outcome carried`,
    outcomes.map((o) => o.contributors.map((c) => c.rank)),
    want.ranks
  );
  check(`${where}: what was dropped, and why`, fired(expansion.dropped), want.dropped);
  check(
    `${where}: whether the filter's answer was substituted`,
    expansion.filter_was_substituted,
    want.filter_was_substituted
  );
  // `precursor_rank` is `enumerate`, so it numbers the kept outcomes from one;
  // the scores it was sorted by have to descend, which is what makes the order
  // above a consequence of the arithmetic rather than of the input's order.
  check(
    `${where}: the ranks are 1..n in order`,
    outcomes.map((o) => o.precursor_rank),
    outcomes.map((_, i) => i + 1)
  );
  if (want.numbers) {
    // The first outcome's, because that is the one the fixture moved. Compared
    // as numbers: JSON.parse and JSON.stringify are both exact for a double,
    // so a difference here is the crate's parser and nothing else.
    check(
      `${where}: the recorded numbers came back unchanged`,
      { plausibility: outcomes[0].plausibility, scscore: outcomes[0].scscore },
      want.numbers
    );
  }
  const scores = outcomes.map((o) => o.precursor_score);
  check(
    `${where}: the precursor scores descend`,
    scores.every((score, i) => i === 0 || scores[i - 1] >= score),
    true
  );
});

// One arithmetic assertion, because the shape numbers are only in the
// recording for this: salicylic acid is not purchasable here, so it takes the
// heuristic's branch at ten heavy atoms and no non-aromatic ring bonds —
// -2 * 10^1.5 — while acetic acid is priced and contributes -ppg/1000.
const first = answers[0].expansion.outcomes[0];
const expected = (-1.5 / 1000 - 2 * Math.pow(10, 1.5)) / 0.4;
check(
  "the relevance heuristic's own number",
  Math.abs(first.precursor_score - expected) < 1e-9,
  true
);

if (failures) {
  console.log(`${failures} check(s) failed`);
  process.exit(1);
}
console.log(`expand_one: ${answers.length} recorded expansions replayed and checked`);
