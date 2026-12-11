// The service worker's part: requests for `/api/` that the browser makes by
// itself are handed to the page that made them.
//
// Upstream's frontend shows every structure as an `<img>` whose address is
// `/api/draw/?smiles=...`. The browser loads those; no script is asked, so
// the patched `fetch` never sees them. This forwards each to its page, where
// the one dispatcher answers, and turns the answer into a response.
//
// It holds nothing. A browser stops an idle worker after about half a
// minute and starts it again when needed, so anything kept here would be
// lost at a time nobody chose.
//
// Loaded by the frontend's own worker (`importScripts`), not registered
// beside it: a page has one controlling worker.
self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/")) return event.respondWith(forward(event, url));
  if (event.request.method !== "GET") return;
  // The runtime's own code, which the page put in a cache when its visitor
  // approved it (`web/shell/init.mjs`): from there, so that answering a
  // question asks no host. The data under it comes by hash and is not this
  // cache's. The shell's few files are asked of the host first, so a new
  // build is seen, and come from the cache when the host is not there.
  if (/\/amnesic-runtime\/(?!data\/)/.test(url.pathname)) return event.respondWith(kept(event.request, true));
  if (/\/amnesic\/[^/]*$/.test(url.pathname) || /\/amnesic-[^/]*\.json$/.test(url.pathname)) {
    return event.respondWith(kept(event.request, false));
  }
  // And what the frontend's own cache leaves out: fonts, and the drawer's
  // template library.
  if (/\.(woff2|ttf|sdf|txt|json|webmanifest)$/.test(url.pathname)) return event.respondWith(kept(event.request, true));
});

const CODE = "amnesic-code";
async function kept(request, first) {
  const cache = await caches.open(CODE);
  const hit = async () => cache.match(request.url.split("#")[0], { ignoreSearch: false });
  if (first) return (await hit()) ?? fetch(request);
  try {
    return await fetch(request);
  } catch (error) {
    const held = await hit();
    if (held) return held;
    throw error;
  }
}

const refusal = (status, detail) =>
  new Response(JSON.stringify({ detail }), { status, headers: { "content-type": "application/json" } });

async function forward(event, url) {
  const client = await self.clients.get(event.clientId || event.resultingClientId);
  if (!client) return refusal(503, "no page is open to answer this");
  let body = null;
  if (event.request.method !== "GET" && event.request.method !== "HEAD") {
    try {
      body = await event.request.clone().json();
    } catch {
      body = null;
    }
  }
  const channel = new MessageChannel();
  const answered = new Promise((resolve) => {
    channel.port1.onmessage = (message) => resolve(message.data);
  });
  client.postMessage(
    { amnesic: "request", method: event.request.method, url: url.pathname + url.search, body },
    [channel.port2]
  );
  const made = await answered;
  return new Response(made.type ? made.body : JSON.stringify(made.body), {
    status: made.status,
    headers: { "content-type": made.type ?? "application/json" },
  });
}
