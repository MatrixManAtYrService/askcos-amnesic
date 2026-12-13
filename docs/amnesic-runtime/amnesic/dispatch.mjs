// One dispatcher: every request the page makes of "the server" ends here.
//
// There are two ways in, a patched `fetch` and a service worker forwarding
// what the browser loads by URL, and they must not be able to disagree. So
// neither holds routes. Both hand `{ method, url, body }` to the one
// `dispatch` this makes, and get `{ status, body }` back.
//
// A route is `{ method, path, handle }`. `path` is literal segments and
// `:name` segments; a trailing slash is not significant. `handle` receives
// `{ method, path, params, query, body }` and returns `{ status, body }`, or
// just a body, which is a 200.
//
// A path nothing answers is not a 404. A 404 from a real server means "no
// such thing"; here it would mean "not built yet", and a client that treats
// the two alike would show an empty result where it should show a gap. It is
// a 501 that names the path, and `missing` is told, so that the list of what
// a client asked for and did not get is a thing one can read.
//
// This file imports nothing.

const segments = (path) => path.split("/").filter((part) => part !== "");

function compile(route) {
  const parts = segments(route.path);
  return {
    ...route,
    method: route.method.toUpperCase(),
    match(method, asked) {
      if (method !== this.method || asked.length !== parts.length) return null;
      const params = {};
      for (let i = 0; i < parts.length; i += 1) {
        if (parts[i].startsWith(":")) params[parts[i].slice(1)] = decodeURIComponent(asked[i]);
        else if (parts[i] !== asked[i]) return null;
      }
      return params;
    },
  };
}

export class Refused extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

export function makeDispatcher(routes, { missing = () => {}, now = () => Date.now() } = {}) {
  const compiled = routes.map(compile);
  const calls = [];

  async function dispatch({ method = "GET", url, body = null }) {
    const started = now();
    const parsed = new URL(url, "http://page.invalid");
    const asked = segments(parsed.pathname);
    const verb = method.toUpperCase();
    let answer;
    const route = compiled.find((one) => one.match(verb, asked) !== null);
    if (!route) {
      missing({ method: verb, path: parsed.pathname });
      answer = { status: 501, body: { detail: `not in this build: ${verb} ${parsed.pathname}` } };
    } else {
      try {
        const made = await route.handle({
          method: verb,
          path: parsed.pathname,
          params: route.match(verb, asked),
          query: Object.fromEntries(parsed.searchParams),
          body,
        });
        answer = made && typeof made === "object" && "status" in made && "body" in made
          ? made
          : { status: 200, body: made };
      } catch (error) {
        answer = error instanceof Refused
          ? { status: error.status, body: { detail: error.message } }
          : { status: 500, body: { detail: String(error?.message ?? error) } };
      }
    }
    // A call that was not answered keeps its reason: the application asking
    // may show its user something else, or nothing. A task that failed says
    // why in `output`, as a task queue's does, and has no `detail`.
    const why = answer.status >= 400
      ? answer.body?.detail ?? (typeof answer.body?.output === "string" ? answer.body.output : null)
      : null;
    calls.push({
      method: verb,
      path: parsed.pathname,
      status: answer.status,
      ms: now() - started,
      ...(why ? { detail: String(why) } : {}),
    });
    return answer;
  }

  return { dispatch, calls, routes: compiled.map(({ method, path }) => ({ method, path })) };
}
