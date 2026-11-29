// Drive the page in a real headless browser and keep what it answers.
//
// usage: node headless.mjs <chromium> <page dir> [out.json] [port]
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
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [chromium, pageDir, outPath = "-", portArg] = process.argv.slice(2);
if (!chromium || !pageDir) {
  console.error("usage: node headless.mjs <chromium> <page dir> [out.json] [port]");
  process.exit(2);
}
const port = Number(portArg ?? 8099);

// The model is 157 MB and the templates are read and parsed before the page
// is ready, so booting is tens of seconds even locally; the corpus is 76
// molecules at roughly 120 ms each. These are ceilings, not expectations.
const BOOT_TIMEOUT_MS = 10 * 60 * 1000;
const RUN_TIMEOUT_MS = 30 * 60 * 1000;

const log = (message) => console.error(`headless: ${message}`);

const deadline = (ms, what) =>
  new Promise((_, reject) =>
    setTimeout(() => reject(new Error(`timed out after ${ms} ms ${what}`)), ms).unref()
  );

// ---------------------------------------------------------------- the server

const serverDir = new URL(".", import.meta.url).pathname;
const digestPath = outPath === "-" ? join(mkdtempSync(join(tmpdir(), "digest-")), "d.json") : outPath;
const server = spawn(
  process.execPath,
  [join(serverDir, "serve.mjs"), pageDir, String(port), digestPath],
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

// -------------------------------------------------------------- the browser

const profile = mkdtempSync(join(tmpdir(), "askcos-chromium-"));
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
    "about:blank",
  ],
  { stdio: ["ignore", "ignore", "pipe"] }
);
browser.stderr.setEncoding("utf8");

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

const { targetId } = await send("Target.createTarget", { url: `http://127.0.0.1:${port}/` });
const { sessionId } = await send("Target.attachToTarget", { targetId, flatten: true });
await send("Runtime.enable", {}, sessionId);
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

log("waiting for the page to load its model...");
const bootDeadline = Date.now() + BOOT_TIMEOUT_MS;
let booted;
while (!booted) {
  if (Date.now() > bootDeadline) {
    throw new Error(`the page was not ready after ${BOOT_TIMEOUT_MS} ms`);
  }
  try {
    booted = await evaluate(
      "window.__error ? { error: String(window.__error) } : window.__ready ? { ready: true } : null",
      30_000
    );
  } catch (error) {
    if (!transient(error)) throw error;
    log(`page still loading (${error.message.replace(/\.$/, "")})`);
  }
  if (!booted) await new Promise((resolve) => setTimeout(resolve, 500));
}
if (booted.error) throw new Error(`the page failed to boot: ${booted.error}`);
log("page ready; running the corpus");

const digest = await evaluate("window.__runCorpus()", RUN_TIMEOUT_MS);
if (!digest?.cases?.length) throw new Error("the page returned no cases");

const serialised = JSON.stringify(digest, null, 1);
if (outPath === "-") process.stdout.write(serialised + "\n");
else writeFileSync(outPath, serialised + "\n");
log(
  `${digest.cases.length} cases, RDKit ${digest.rdkit_version}, ` +
    `ONNX Runtime Web ${digest.ort_version}` +
    (outPath === "-" ? "" : ` -> ${outPath}`)
);

// ----------------------------------------------------------------- shut down

// The answers are already written, so nothing from here on may fail the run.
// chromium keeps writing its profile out for a moment after SIGTERM, and an
// immediate recursive delete loses the race with ENOTEMPTY — so wait for it
// to be gone, and treat a leftover temporary directory as untidiness rather
// than as a failed check.
socket.close();
server.kill("SIGTERM");

const exited = new Promise((resolve) => browser.once("exit", resolve));
browser.kill("SIGTERM");
await Promise.race([exited, new Promise((resolve) => setTimeout(resolve, 10_000))]);

try {
  rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
} catch (error) {
  log(`left ${profile} behind: ${error.code ?? error.message}`);
}
process.exit(0);
