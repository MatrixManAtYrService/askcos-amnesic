// Replay to a fixed point: the one loop a live service is made of.
//
// A port in this style is a pure function of a *recording* — everything its
// callees said, keyed by what they were asked. Handed a recording that is
// short, it does not guess: it says what was missing. So running it live is
// this loop:
//
//     run over the recording -> it names what is missing
//     answer exactly those questions, write the answers into the recording
//     run again
//
// until nothing is missing. Three properties fall out, and they are why the
// loop is here rather than a callback interface into the port:
//
// - what runs live is what was verified by replay, unchanged;
// - when the loop ends, the recording is complete, so it *is* the trace, the
//   cache entry and the thing a state file saves — replaying it needs no
//   service at all;
// - `fill` may be asynchronous (a model, a query engine, a worker) while the
//   port stays synchronous.
//
// The price is running the port once per round. A caller for whom that
// matters should measure it; `rounds` is returned so that it can.
//
// This file knows nothing about what is being replayed. It imports nothing.

export class Stalled extends Error {}

// `run(recording)` returns `{ done: true, value }` or
// `{ done: false, missing: [...] }`, the misses in the order they were met.
// `fill(recording, missing)` must answer at least the first of them and
// returns nothing. It need not answer the rest, and often should not: a port
// carries on past a miss with a neutral value, so everything it asks after the
// first miss it may be asking by mistake. A round that asks for exactly what
// the last one asked for is a stall, and is an error rather than a spin.
export async function replayToFixpoint({ recording, run, fill, limit = 10000 }) {
  let rounds = 0;
  let last = null;
  for (;;) {
    const step = run(recording);
    if (step.done) return { value: step.value, recording, rounds };
    if (!Array.isArray(step.missing) || step.missing.length === 0) {
      throw new Stalled("the replay is incomplete and names nothing it is missing");
    }
    const asking = JSON.stringify(step.missing);
    if (asking === last) {
      throw new Stalled(
        `the replay asked twice running for the same answers, so filling them changed nothing: ${asking.slice(0, 400)}`
      );
    }
    last = asking;
    rounds += 1;
    if (rounds > limit) throw new Stalled(`no fixed point after ${limit} rounds`);
    await fill(recording, step.missing);
  }
}
