// The first script upstream's frontend page runs: it puts the page's own
// dispatcher where the frontend's server would be.
//
// A classic script, loaded before the frontend's module, because the
// frontend's first act is to ask its server for its configuration and that
// call has to find `amnesicFetch` already there. The runtime behind it takes
// seconds to load; a call made before then waits for it.
//
// Two ways in, one dispatcher (`amnesic/dispatch.mjs`):
//
//   amnesicFetch     what the frontend's API client calls in place of `fetch`
//                    (`nix/frontend/one-fetch.patch`)
//   the service      what the browser loads by URL, an `<img>` of a structure
//   worker           above all, forwarded here by `sw.js`
//
// Only `/api/` is answered. Anything else goes to the network as it would.
(() => {
  // Opened by itself, this page has no bar, no amnesic view and nothing to
  // save a session with, and a visitor who typed the site's address did not
  // ask for that. So a top-level visit goes to the shell, at the same place.
  // `#alone` keeps the page as it is, for this tab from then on: that is the
  // frontend with a runtime of its own, which stage 4's driver measures.
  let framed = false;
  try {
    framed = window.parent !== window && Boolean(window.parent.amnesicShell);
  } catch {
    // A parent of another origin is not a shell of ours.
  }
  if (location.hash === "#alone") sessionStorage.setItem("amnesicAlone", "1");
  // Where the site is served, which a project's Pages puts under a path:
  // the page's `<base>`, written when the site is assembled.
  const site = new URL(document.baseURI);
  if (!framed && window.parent === window && !sessionStorage.getItem("amnesicAlone")) {
    location.replace(`${site.pathname}amnesic/#${location.pathname}${location.search}`);
    return;
  }

  const base = new URL("amnesic-runtime/", site).href;

  // -- who is logged in ---------------------------------------------------------
  // The frontend keeps a visitor out of the planner until it holds a token,
  // and gets one from a login server. There is none; every visitor is the
  // gateway's guest (`web/runtime/frontend.mjs`), so the token is a label.
  if (!localStorage.getItem("accessToken")) {
    localStorage.setItem("accessToken", "amnesic-guest");
    localStorage.setItem("username", "guest");
    localStorage.setItem("guestAccount", "true");
  }

  // Before the frontend's module runs, because it reads its settings as it
  // starts: see `defaults.js`, which the page loads ahead of this.
  const MODEL = "bkms_metabolic";
  globalThis.amnesicDefaults.seedSettings(localStorage, MODEL);

  // Inside the shell (`web/shell`), the runtime is the shell's: one set of
  // modules, one queue and one store for both views, which is the reason
  // the two views are one page. Opened by itself, this page starts its own.
  let shell = null;
  try {
    if (window.parent !== window && window.parent.amnesicShell) shell = window.parent.amnesicShell;
  } catch {
    // A parent of another origin is not a shell of ours.
  }
  const booted = shell
    ? Promise.resolve(shell.booted)
    : import(new URL("web/runtime/tab.mjs", base).href).then(({ bootTab }) => bootTab({ base }));
  booted.catch((error) => console.error("amnesic: the runtime did not start", error));

  const answer = async ({ method, url, body }) => {
    const tab = await booted;
    return tab.dispatch({ method, url, body });
  };

  const ours = (url) => {
    const parsed = new URL(url, location.href);
    return parsed.origin === location.origin && parsed.pathname.startsWith("/api/");
  };

  globalThis.amnesicFetch = async (url, options = {}) => {
    if (!ours(url)) return fetch(url, options);
    let body = null;
    if (typeof options.body === "string") {
      try {
        body = JSON.parse(options.body);
      } catch {
        body = options.body;
      }
    }
    const parsed = new URL(url, location.href);
    const made = await answer({ method: options.method ?? "GET", url: parsed.pathname + parsed.search, body });
    const text = made.type ? made.body : JSON.stringify(made.body);
    return new Response(text, {
      status: made.status,
      headers: { "content-type": made.type ?? "application/json" },
    });
  };

  // -- what the browser loads by URL ---------------------------------------------
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.addEventListener("message", async (event) => {
      const asked = event.data;
      if (asked?.amnesic !== "request") return;
      const port = event.ports[0];
      try {
        port.postMessage(await answer(asked));
      } catch (error) {
        port.postMessage({ status: 500, body: { detail: String(error?.message ?? error) } });
      }
    });
    navigator.serviceWorker.startMessages();
  }

  // For the shell, and for a driver.
  globalThis.amnesic = { booted, base };
})();
