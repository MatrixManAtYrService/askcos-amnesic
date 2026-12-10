// Drive the page in a real headless browser and keep what it answers.
//
// usage: node headless.mjs <chromium> <page dir> [out.json] [port] \
//          [--path /index.html] [--ready __ready] [--call __runCorpus] \
//          [--run-minutes 30] [--inject script.js] [--spa] \
//          [--overlay served/name=file ...] \
//          [--origin https://host:port] [--trust-spki <base64 sha256>] \
//          [--prefix /path/] [--pages] [--profile dir] [--facts] \
//          [--resolve "EXCLUDE host"] [--unpluggable]
//
// `--prefix` and `--pages` are the server's: the directory under a path, and
// answered as GitHub's Pages answers. `--path` is then given with the prefix.
// `--profile` is a browser profile to use and leave behind, so that a second
// run is a second visit: what the first kept in the origin's storage and
// its service worker are still there. `--facts` writes `<out.json>.page.json`
// as `--origin` does, for a page this driver serves itself.
//
// `--origin` drives a page somebody else is serving, and starts no server:
// the page directory is then not read, and `-` will do for it. The browser
// is told to resolve no name at all, so anything the page asks of a host
// other than that one fails, as it would with the network unplugged; and
// every address any document or worker of the page requested is written to
// `<out.json>.page.json`, with whether the page was a secure context, was
// cross-origin isolated, and had its service worker. `--trust-spki` is
// chromium's `--ignore-certificate-errors-spki-list`: one certificate's key
// trusted by this throwaway profile, for a host whose authority is not in
// the machine's store.
// the machine's store. `--resolve` puts rules ahead of that one, in
// chromium's `--host-resolver-rules` form: `EXCLUDE host` for a second host
// the page may reach (its data's), `MAP host 127.0.0.1:port` to answer for
// a host from this machine.
//
// `--inject` evaluates a script in the page before waiting for the ready
// flag: for a page that is not ours to put a test hook in (upstream's
// frontend), the hook arrives this way and the page is served untouched.
// `--spa` is passed to the server.
//
// The four options exist because the page is not one page: the retro step and
// the pricer boot different things and are asked different questions, and a
// second driver would be a second copy of the CDP handling, the boot poll and
// the shutdown dance. What stays fixed is the shape -- serve the directory,
// open one page, wait for a flag the page sets itself, call one function, keep
// what it returns.
//
// This is the piece phase 2c was missing: the page and both halves of the
// comparison existed, but only a person clicking a button produced the
// candidate's answers, so "the tab agrees with upstream" could not be a check.
//
// It speaks the DevTools protocol over node's built-in WebSocket rather than
// taking a dependency on puppeteer or playwright. The reason is the same one
// serve.mjs is hand-written: the page's claim is that a static host and a
// browser are enough, and a driver that ships its own browser build is a
// worse witness to that than one that drives whatever chromium it is given.
// What it needs is small — open a tab, wait for the page to say it is ready,
// call one function, take the result.
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const argv = process.argv.slice(2);
const options = { path: "/", ready: "__ready", call: "__runCorpus", "run-minutes": "30", inject: "", origin: "", "trust-spki": "", prefix: "", profile: "", resolve: "", overlay: [] };
let spa = false;
let pages = false;
let facts = false;
let unpluggable = false;
// `--no-network`: no name resolves, the page's own host included, so what
// opens is what the browser kept on an earlier visit to the same profile.
let noNetwork = false;
const positional = [];
for (let at = 0; at < argv.length; at += 1) {
  const name = argv[at].startsWith("--") ? argv[at].slice(2) : null;
  if (name === "overlay") options.overlay.push(argv[++at]);
  else if (name === "spa") spa = true;
  else if (name === "pages") pages = true;
  else if (name === "facts") facts = true;
  else if (name === "unpluggable") unpluggable = true;
  else if (name === "no-network") noNetwork = true;
  else if (name !== null && name in options) options[name] = argv[++at];
  else if (name !== null) {
    console.error(`headless: no such option as --${name}`);
    process.exit(2);
  } else positional.push(argv[at]);
}
const [chromium, pageDir, outPath = "-", portArg] = positional;
if (
  !chromium ||
  !pageDir ||
  Object.values(options).flat().some((value) => value === undefined)
) {
  console.error(
    "usage: node headless.mjs <chromium> <page dir> [out.json] [port] " +
      "[--path /index.html] [--ready __ready] [--call __runCorpus] [--overlay name=file ...]"
  );
  process.exit(2);
}
const port = Number(portArg ?? 8099);

// The model is 157 MB and the templates are read and parsed before the page
// is ready, so booting is tens of seconds even locally; the corpus is 76
// molecules at roughly 120 ms each. These are ceilings, not expectations.
const BOOT_TIMEOUT_MS = 10 * 60 * 1000;
// The retro corpus is a minute; a dozen searches in a tab are an hour or two.
const RUN_TIMEOUT_MS = Number(options["run-minutes"]) * 60 * 1000;

const log = (message) => console.error(`headless: ${message}`);

const deadline = (ms, what) =>
  new Promise((_, reject) =>
    setTimeout(() => reject(new Error(`timed out after ${ms} ms ${what}`)), ms).unref()
  );

// ---------------------------------------------------------------- the server

const digestPath = outPath === "-" ? join(mkdtempSync(join(tmpdir(), "digest-")), "d.json") : outPath;
let server = null;
let origin = options.origin.replace(/\/+$/, "");
if (!origin) {
  const serverDir = new URL(".", import.meta.url).pathname;
  server = spawn(
    process.execPath,
    [join(serverDir, "serve.mjs"), pageDir, String(port), digestPath, ...(spa ? ["--spa"] : []), ...(pages ? ["--pages"] : []), ...(unpluggable ? ["--unpluggable"] : []),
      ...(options.prefix ? ["--prefix", options.prefix] : []), ...options.overlay],
    { stdio: ["ignore", "pipe", "inherit"] }
  );
  server.stdout.setEncoding("utf8");
  const serving = new Promise((resolve) => {
    server.stdout.on("data", (chunk) => {
      if (chunk.includes("serving")) resolve();
      // One line per request is how a missing asset announces itself.
      for (const line of chunk.split("\n")) if (line.startsWith("404")) log(`server: ${line}`);
    });
  });
  await Promise.race([serving, deadline(30_000, "waiting for the static server")]);
  log(`serving ${pageDir} on 127.0.0.1:${port}`);
  origin = `http://127.0.0.1:${port}`;
} else {
  log(`driving ${origin}, served by somebody else`);
}

// -------------------------------------------------------------- the browser

const profile = options.profile || mkdtempSync(join(tmpdir(), "askcos-chromium-"));
const browser = spawn(
  chromium,
  [
    "--headless=new",
    "--remote-debugging-port=0",
    `--user-data-dir=${profile}`,
    // A fermenter's guest has no GPU, a small /dev/shm and no reason to let
    // the page reach anything but the server beside it.
    "--disable-gpu",
    "--disable-dev-shm-usage",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-extensions",
    "--js-flags=--max-old-space-size=4096",
    // Somebody else's page: no name resolves, so only an address reaches
    // anything, and the one certificate named is the one trusted.
    ...(options.origin
      ? [`--host-resolver-rules=${options.resolve ? `${options.resolve}, ` : ""}MAP * ~NOTFOUND${noNetwork ? "" : `, EXCLUDE ${new URL(options.origin).hostname}`}`]
      : []),
    ...(options["trust-spki"] ? [`--ignore-certificate-errors-spki-list=${options["trust-spki"]}`] : []),
    // A public page whose data host is answered from this machine is a
    // public page asking a local address, which a browser refuses or asks
    // its user about.
    ...(options.resolve.includes("MAP ")
      ? ["--disable-features=LocalNetworkAccessChecks,BlockInsecurePrivateNetworkRequests,PrivateNetworkAccessSendPreflights"]
      : []),
    "about:blank",
  ],
  { stdio: ["ignore", "ignore", "pipe"] }
);
browser.stderr.setEncoding("utf8");

// A check that gives up throws, and the server and the browser would outlive
// it and hold whatever ran this open: an experiment was left "running" for a
// night that way. Whatever ends this process ends them.
process.on("exit", () => {
  server?.kill("SIGTERM");
  browser.kill("SIGTERM");
});

let browserWs;
const listening = new Promise((resolve) => {
  let buffered = "";
  browser.stderr.on("data", (chunk) => {
    buffered += chunk;
    const found = buffered.match(/DevTools listening on (ws:\S+)/);
    if (found) resolve((browserWs = found[1]));
  });
});
await Promise.race([listening, deadline(60_000, "waiting for chromium")]);
log(`chromium at ${browserWs}`);

// ------------------------------------------------------------------ the CDP

let nextId = 0;
const pending = new Map();
const requested = [];
const socket = new WebSocket(browserWs);
await new Promise((resolve, reject) => {
  socket.addEventListener("open", resolve, { once: true });
  socket.addEventListener("error", () => reject(new Error("could not connect to chromium")), {
    once: true,
  });
});

socket.addEventListener("message", (event) => {
  const message = JSON.parse(event.data);
  if (message.id !== undefined && pending.has(message.id)) {
    const { resolve, reject } = pending.get(message.id);
    pending.delete(message.id);
    if (message.error) reject(new Error(message.error.message));
    else resolve(message.result);
    return;
  }
  // The page's own log is the only account of what it did; a failure during
  // boot shows up here and nowhere else.
  if (message.method === "Runtime.consoleAPICalled") {
    const text = (message.params.args ?? [])
      .map((a) => a.value ?? a.description ?? "")
      .join(" ")
      .trim();
    if (text) log(`page: ${text}`);
  }
  if (message.method === "Runtime.exceptionThrown") {
    log(`page threw: ${message.params.exceptionDetails?.exception?.description ?? "?"}`);
  }
  // Every address asked for, by the page, its frames and its workers.
  if (message.method === "Network.requestWillBeSent") requested.push(message.params.request.url);
  if (message.method === "Target.attachedToTarget") {
    const child = message.params.sessionId;
    send("Network.enable", {}, child).catch(() => {});
    send("Target.setAutoAttach", { autoAttach: true, waitForDebuggerOnStart: false, flatten: true }, child).catch(() => {});
  }
  if (message.method === "Inspector.targetCrashed") {
    log("the tab crashed (out of memory, most likely)");
  }
});

const send = (method, params = {}, sessionId) => {
  const id = ++nextId;
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    socket.send(JSON.stringify({ id, method, params, sessionId }));
  });
};

const { targetId } = await send("Target.createTarget", { url: "about:blank" });
const { sessionId } = await send("Target.attachToTarget", { targetId, flatten: true });
await send("Runtime.enable", {}, sessionId);
if (options.origin || facts) {
  await send("Network.enable", {}, sessionId);
  await send("Target.setAutoAttach", { autoAttach: true, waitForDebuggerOnStart: false, flatten: true }, sessionId);
}
const went = await send("Page.navigate", { url: `${origin}${options.path}` }, sessionId);
if (went.errorText) throw new Error(`the browser could not open ${origin}${options.path}: ${went.errorText}`);
await send("Inspector.enable", {}, sessionId);

const evaluate = async (expression, timeoutMs) => {
  const result = await Promise.race([
    send(
      "Runtime.evaluate",
      { expression, awaitPromise: true, returnByValue: true },
      sessionId
    ),
    deadline(timeoutMs, "evaluating in the page"),
  ]);
  if (result.exceptionDetails) {
    throw new Error(
      result.exceptionDetails.exception?.description ?? result.exceptionDetails.text
    );
  }
  return result.result.value;
};

// `window.__ready` is set by the page's own boot, `window.__error` if it
// failed, and waiting for one of them is how the driver avoids racing the
// 157 MB model load with no sleep and no guess.
//
// The poll runs here rather than in the page. A promise that waits inside the
// page has to survive the navigation that `Target.createTarget` kicked off,
// and it does not: when the new document commits, the context the promise
// lives in is destroyed and the evaluate fails with "Execution context was
// destroyed". Short evaluates from this side can simply be retried, and the
// same retry covers the window before the first context exists at all.
const transient = (error) =>
  /Execution context was destroyed|Cannot find context|Inspected target navigated/i.test(
    error.message
  );

// A script of the driver's own, for a page with no hook of its own. It is
// evaluated once the document has loaded; the retry is for the navigation
// still under way.
if (options.inject) {
  const source = readFileSync(options.inject, "utf8");
  const injectDeadline = Date.now() + 60_000;
  for (;;) {
    try {
      const state = await evaluate("document.readyState", 30_000);
      if (state === "complete" || state === "interactive") {
        await evaluate(source, 30_000);
        break;
      }
    } catch (error) {
      if (!transient(error)) throw error;
    }
    if (Date.now() > injectDeadline) throw new Error("the page never loaded far enough to inject into");
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  log(`injected ${options.inject}`);
}

log(`waiting for ${options.path} to set window.${options.ready}...`);
const bootDeadline = Date.now() + BOOT_TIMEOUT_MS;
let booted;
while (!booted) {
  if (Date.now() > bootDeadline) {
    throw new Error(`the page was not ready after ${BOOT_TIMEOUT_MS} ms`);
  }
  try {
    booted = await evaluate(
      `window.__error ? { error: String(window.__error) } : ` +
        `window.${options.ready} ? { ready: true } : null`,
      30_000
    );
  } catch (error) {
    if (!transient(error)) throw error;
    log(`page still loading (${error.message.replace(/\.$/, "")})`);
  }
  if (!booted) await new Promise((resolve) => setTimeout(resolve, 500));
}
if (booted.error) throw new Error(`the page failed to boot: ${booted.error}`);
log(`page ready; calling window.${options.call}()`);

const answered = await evaluate(`window.${options.call}()`, RUN_TIMEOUT_MS);
// Every page here answers with a list of per-molecule results under some key,
// and an empty one means the page ran and found nothing to say -- which is
// never what was asked for and would otherwise be written out as a file the
// comparison reads as "no disagreements".
const listed = Object.entries(answered ?? {}).find(([, value]) => Array.isArray(value));
if (!listed || listed[1].length === 0) {
  throw new Error(`window.${options.call}() returned nothing to compare`);
}

const serialised = JSON.stringify(answered, null, 1);
if (outPath === "-") process.stdout.write(serialised + "\n");
else writeFileSync(outPath, serialised + "\n");
log(
  `${listed[1].length} ${listed[0]}` +
    (answered.rdkit_version ? `, RDKit ${answered.rdkit_version}` : "") +
    (answered.ort_version ? `, ONNX Runtime Web ${answered.ort_version}` : "") +
    (answered.duckdb_version ? `, DuckDB-WASM ${answered.duckdb_version}` : "") +
    (outPath === "-" ? "" : ` -> ${outPath}`)
);

if (options.origin || facts) {
  const said = await evaluate(
    `({ secure: isSecureContext, isolated: crossOriginIsolated, ` +
      `service_worker: Boolean(navigator.serviceWorker && navigator.serviceWorker.controller), ` +
      `frames_isolated: [...document.querySelectorAll("iframe")].map((f) => f.contentWindow.crossOriginIsolated) })`,
    30_000
  );
  const elsewhere = [...new Set(requested.filter((url) => /^(https?|wss?):/.test(url) && !url.startsWith(origin + "/")))];
  const page = { origin, ...said, requests: requested.length, elsewhere };
  log(`page: ${JSON.stringify({ ...page, elsewhere: elsewhere.length })}`);
  for (const url of elsewhere.slice(0, 20)) log(`asked elsewhere: ${url.slice(0, 200)}`);
  if (outPath !== "-") writeFileSync(`${outPath}.page.json`, JSON.stringify(page, null, 1) + "\n");
}

// ----------------------------------------------------------------- shut down

// The answers are already written, so nothing from here on may fail the run.
// chromium keeps writing its profile out for a moment after SIGTERM, and an
// immediate recursive delete loses the race with ENOTEMPTY — so wait for it
// to be gone, and treat a leftover temporary directory as untidiness rather
// than as a failed check.
const exited = new Promise((resolve) => browser.once("exit", resolve));
// Asked to close, the browser writes out what its pages kept; killed, it
// may not, and a profile left for a second visit would then lack what the
// first put in `localStorage` in its last seconds.
if (options.profile) {
  send("Browser.close", {}).catch(() => {});
  await Promise.race([exited, new Promise((resolve) => setTimeout(resolve, 10_000))]);
}
socket.close();
// The server too, so that the next run finds its port free.
const served = server ? new Promise((resolve) => server.once("exit", resolve)) : null;
server?.kill("SIGTERM");
browser.kill("SIGTERM");
await Promise.race([Promise.all([exited, served]), new Promise((resolve) => setTimeout(resolve, 10_000))]);

if (!options.profile) {
  try {
    rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  } catch (error) {
    log(`left ${profile} behind: ${error.code ?? error.message}`);
  }
}
process.exit(0);
