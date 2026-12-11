// Calls across a message port: a page and its worker, or two ends of a
// `MessageChannel`.
//
// An endpoint is anything with `postMessage` and `addEventListener("message")`:
// a `Worker`, a worker's own global scope, a `MessagePort`. Arguments and
// results cross by structured clone, so both sides hold their own copies and
// neither can reach into the other.
//
// This file imports nothing.

const start = (endpoint) => {
  // A `MessagePort` delivers nothing until it is started; a `Worker` has no
  // such method.
  if (typeof endpoint.start === "function") endpoint.start();
};

// Answer calls arriving on `endpoint` from `handlers`, an object of functions
// that may be asynchronous. A method that is not there is an error at the
// caller, by name.
export function serve(endpoint, handlers) {
  endpoint.addEventListener("message", async (event) => {
    const { call, method, args } = event.data ?? {};
    if (call === undefined) return;
    try {
      const handler = handlers[method];
      if (typeof handler !== "function") throw new Error(`nothing here answers ${method}`);
      endpoint.postMessage({ reply: call, value: await handler(...(args ?? [])) });
    } catch (error) {
      endpoint.postMessage({
        reply: call,
        error: { name: error?.name ?? "Error", message: String(error?.message ?? error) },
      });
    }
  });
  start(endpoint);
}

// `client(endpoint).call(method, ...args)` resolves with what the handler
// returned, or rejects with an `Error` carrying the far side's name and
// message.
export function client(endpoint) {
  let next = 0;
  const waiting = new Map();
  endpoint.addEventListener("message", (event) => {
    const { reply, value, error } = event.data ?? {};
    if (reply === undefined || !waiting.has(reply)) return;
    const { resolve, reject } = waiting.get(reply);
    waiting.delete(reply);
    if (error) {
      const raised = new Error(error.message);
      raised.name = error.name;
      reject(raised);
    } else resolve(value);
  });
  start(endpoint);
  return {
    call(method, ...args) {
      const call = ++next;
      return new Promise((resolve, reject) => {
        waiting.set(call, { resolve, reject });
        endpoint.postMessage({ call, method, args });
      });
    },
    get waiting() {
      return waiting.size;
    },
  };
}
