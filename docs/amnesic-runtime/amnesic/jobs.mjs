// Submit, then poll: the protocol a task queue speaks, with no queue.
//
// A server with workers answers "start this" with an id at once and "how is
// it going" until it is done. A page that replaces that server has to speak
// the same protocol, because the client it serves was written against it.
// This is the whole of it: a job is submitted, runs when its turn comes, and
// can be asked about by id for as long as the page lives.
//
// One job runs at a time, in the order submitted. What a job does is the
// caller's business: `work` is any function returning a promise.
//
// This file imports nothing.

export const PENDING = "pending";
export const STARTED = "started";
export const SUCCESS = "success";
export const FAILURE = "failure";

// `newId()` names a job; `now()` is a clock in milliseconds. Both are handed
// in so that a test can make them deterministic.
export function makeJobs({ newId = () => crypto.randomUUID(), now = () => Date.now() } = {}) {
  const jobs = new Map();
  let tail = Promise.resolve();

  const view = (job) => {
    const { work: _work, ...seen } = job;
    return { ...seen };
  };

  return {
    // Returns the id at once. `kind` is a label for whoever lists the queue.
    submit(kind, work) {
      const job = { id: newId(), kind, state: PENDING, submitted: now() };
      jobs.set(job.id, job);
      tail = tail.then(async () => {
        job.state = STARTED;
        job.started = now();
        try {
          job.value = await work(job);
          job.state = SUCCESS;
        } catch (error) {
          job.error = { name: error?.name ?? "Error", message: String(error?.message ?? error) };
          job.state = FAILURE;
        }
        job.finished = now();
      });
      return job.id;
    },
    // `null` for an id nobody submitted. A task queue would say "pending"
    // for ever; whether to imitate that is the caller's decision.
    get(id) {
      const job = jobs.get(id);
      return job ? view(job) : null;
    },
    list: () => [...jobs.values()].map(view),
    // Resolves when everything submitted so far has finished.
    idle: () => tail,
  };
}
