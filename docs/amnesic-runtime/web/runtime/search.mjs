// A tree search, live: a ported planner over the tab's own services.
//
// The same loop as one expansion (`expand.mjs`), one level up. A planner
// replays a recording of what *its* callees said — expansions, prices,
// history, canonical forms — and names what the recording lacks; this answers
// from the live services, the expansions by running `expandLive`.
//
// What comes out is a complete recording of the search. Replayed through the
// planner it gives the same answer with no model loaded, which is what a
// state file and a cache entry are; and because its shape is the shape
// `nix/golden/search_in_process.py` takes as a world, upstream's own planner
// can be run over it.
import { replayToFixpoint } from "../../amnesic/replay.mjs";
import { Unavailable, expandLive, parseMissing, upstreamResults } from "./expand.mjs";

export const emptySearchRecording = () => ({
  expansions: {},
  canonical: {},
  price: {},
  historian: {},
  scscore: {},
  rings: {},
});

const now = () =>
  typeof performance === "object" ? performance.now() : Number(process.hrtime.bigint()) / 1e6;

// `planner`: `{ name, replay(requestJson) -> answerJson }`, the wasm-bindgen
// entry of `modules/mcts` or `modules/retro_star`.
// `expandOne`: the wasm-bindgen module of `modules/expand_one`.
// `services`: what `makeServices` returned.
//
// Returns the planner's own `Answer` and its text, the complete request, the
// recording behind every expansion the search asked for, and what the loop
// cost: `rounds` replays of the planner, `replayMs` spent inside them.
//
// `seconds` is upstream's other bound, `expansion_time`: a wall clock. Left
// null, `options` bounds the search and is what it says. Given, the search
// runs an iteration more for as long as the clock has not run out, which is
// upstream's `while elapsed < expansion_time and not done`, and the request
// that comes back names the number of iterations it reached. So what was
// bounded by a clock is kept as a search bounded by a count, and replays.
// The clock starts here: the template sets asked for are loaded before this
// is called (`assemble.mjs`), as upstream's are before a request arrives.
export async function searchLive({ planner, expandOne, services }, target, options, expandOptions, seconds = null) {
  // The historian's counts are stored on every chemical and read by one
  // termination criterion. A runtime answers them from the precedent counts
  // it holds, which may be none: zero is then what upstream's own client
  // answers when the service is down. Stopping on them is not ported.
  const logic = JSON.stringify(options.termination_logic ?? {});
  if (options.min_history || /history/i.test(logic)) {
    throw new Unavailable("stopping a search on a chemical's history is not in this build");
  }

  const expansions = {};
  // The crate's own text for each, which is what a replay of that expansion's
  // recording has to give back.
  const expansionTexts = {};
  let replayMs = 0;

  async function fill(recording, missing) {
    const wants = missing.map(parseMissing);
    // Only the first miss is certainly a question the real search asks: the
    // planner carries on past a miss with a neutral answer — a missing
    // expansion reads as a dead end, a missing canonical form as an
    // unreadable precursor — so everything after it may be asked by mistake.
    //
    // Answering a cheap question by mistake costs microseconds and leaves an
    // unread entry in the recording. Answering an expansion by mistake costs a
    // model call. So: the cheap questions ahead of the first expansion are
    // answered together, and an expansion is answered only when it is the
    // first thing missing, which is when it is certain.
    const first = wants.findIndex((want) => want.what === "expand_one");
    const taken = first === -1 ? wants : first === 0 ? wants.slice(0, 1) : wants.slice(0, first);

    const priced = taken.filter((want) => want.what === "price").map((want) => want.key);
    if (priced.length > 0) {
      const started = now();
      const answers = await services.prices(priced);
      priced.forEach((smiles, i) => {
        const { ppg, source } = answers[i];
        // Upstream hands the catalogue row's `properties` on; the page's
        // catalogue carries price and source only, so that is what is here.
        recording.price[smiles] = { ppg, properties: ppg ? { source } : null };
      });
      services.charge("search.price", priced.length, now() - started);
    }

    // `Historian.lookup_smiles` with no corpus named, which is every one,
    // and canonicalising first, as its default is.
    const seen = taken.filter((want) => want.what === "historian").map((want) => want.key);
    if (seen.length > 0) {
      const started = now();
      const answers = await services.precedents(seen.map((smiles) => services.canonicalPlain(smiles) || smiles));
      seen.forEach((smiles, i) => {
        recording.historian[smiles] = answers[i];
      });
      services.charge("search.historian", seen.length, now() - started);
    }

    for (const { what, key } of taken) {
      const started = now();
      if (what === "price" || what === "historian") continue;
      if (what === "canonicalize") {
        recording.canonical[key] = services.canonicalPlain(key);
      } else if (what === "scscore") {
        recording.scscore[key] = services.scscore(key);
      } else if (what === "rings") {
        const rings = services.numRings(key);
        if (rings === null || rings === undefined) {
          throw new Error(`rings: the chemistry module cannot read ${JSON.stringify(key)}`);
        }
        recording.rings[key] = rings;
      } else if (what === "expand_one") {
        const expanded = await expandLive(expandOne, services, key, expandOptions);
        expansions[key] = expanded.request;
        expansionTexts[key] = expanded.text;
        // A refusal is upstream's `status: FAIL`, which `ExpandOneAPI` turns
        // into `None` and the planner into a chemical with no precursors.
        recording.expansions[key] = upstreamResults(expanded) ?? [];
      } else {
        throw new Error(`the planner asked for ${what}, which this runtime does not answer`);
      }
      services.charge(`search.${what}`, 1, now() - started);
    }
  }

  const recording = emptySearchRecording();
  const bounded = (bound) =>
    replayToFixpoint({
      recording,
      run(recording) {
        const started = now();
        const text = planner.replay(JSON.stringify({ target, options: bound, recording }));
        replayMs += now() - started;
        const answered = JSON.parse(text);
        return answered.outcome === "incomplete"
          ? { done: false, missing: answered.missing }
          : { done: true, value: { answer: answered, text } };
      },
      fill,
      limit: 100000,
    });

  if (seconds === null) {
    const { value, rounds } = await bounded(options);
    return { ...value, request: { target, options, recording }, expansions, expansionTexts, rounds, replayMs };
  }

  // By the clock. Each pass is the search of one iteration more over the
  // same recording, so it asks only for what the new iteration needs. It
  // ends when the clock has run out, or when an iteration more changed
  // nothing: the tree is exhausted, or another bound was met first.
  const started = now();
  let rounds = 0;
  for (let iterations = 1; ; iterations += 1) {
    const bound = { ...options, max_iterations: iterations };
    const pass = await bounded(bound);
    rounds += pass.rounds + 1;
    const reached = pass.value.answer.payload?.stats?.total_iterations;
    const elapsed = (now() - started) / 1000;
    if (pass.value.answer.outcome !== "searched" || reached < iterations || elapsed >= seconds) {
      return {
        ...pass.value, request: { target, options: bound, recording }, expansions, expansionTexts, rounds, replayMs,
        clock: { seconds, elapsed, iterations: reached ?? null },
      };
    }
  }
}
