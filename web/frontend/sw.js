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
  if (url.origin !== self.location.origin || !url.pathname.startsWith("/api/")) return;
  event.respondWith(forward(event, url));
});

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
