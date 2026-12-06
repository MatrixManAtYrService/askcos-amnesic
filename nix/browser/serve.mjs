// A static file server for the page, with the MIME types WASM needs.
//
// usage: node serve.mjs <directory> [port] [digest.json] [--spa] [--isolate]
//          [--host 0.0.0.0] [--tls cert.pem key.pem] [served/name=file ...]
//
// `--isolate` sends the three headers that make a page cross-origin isolated,
// on every response. `--host` is the address listened on, 127.0.0.1 unless
// said. `--tls` serves HTTPS: a page opened from another machine is a secure
// context only then, and without one there is no service worker and no
// isolation, whatever the headers say.
//
// `--spa` answers a path that names no file and has no extension with
// `/index.html`: a single-page application that keeps its place in the URL
// (upstream's frontend does) is reloaded at paths only its router knows.
//
// Written out rather than borrowed because the page's whole claim is that a
// host serving static files is enough, and that claim is only as good as the
// headers: `WebAssembly.instantiateStreaming` refuses anything that is not
// application/wasm, and a module script must not be served as text/plain.
//
// It also accepts one POST, to /digest, and writes the body to a file. The
// page has no other way to hand its answers back for comparison with the
// node-side run, and a headless check will want the same door.
import { createReadStream, readFileSync, statSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { createServer as createSecureServer } from "node:https";
import { extname, join, normalize, resolve } from "node:path";

// A log line must never be fatal. When a driver runs this as a child and then
// exits, stdout closes under it mid-request, and an unhandled EPIPE would take
// the server down — in the worst case after the page has posted its answers
// but before they are written.
process.stdout.on("error", (error) => {
  if (error.code !== "EPIPE") throw error;
});

const root = resolve(process.argv[2] ?? ".");
const port = Number(process.argv[3] ?? 8099);
const digestPath = resolve(process.argv[4] ?? "browser-digest.json");

// Files that are not in the page's own directory, laid over it by path.
//
// The page directory is a store path, so it holds what a visitor downloads and
// nothing a run decides. The pricer's real catalogue and the molecules a
// particular comparison asks about are both decided by a run -- the catalogue
// is built from Mongo, the corpus is drawn per seed -- so they arrive here
// instead. The page fetches the same URLs either way, and what it ships is a
// fixture that answers when nothing is laid over it.
const rest = [];
let spa = false;
let isolate = false;
let host = "127.0.0.1";
let tls = null;
for (let at = 5; at < process.argv.length; at += 1) {
  const one = process.argv[at];
  if (one === "--spa") spa = true;
  else if (one === "--isolate") isolate = true;
  else if (one === "--host") host = process.argv[++at];
  else if (one === "--tls") tls = { cert: readFileSync(process.argv[++at]), key: readFileSync(process.argv[++at]) };
  else rest.push(one);
}
// What a host has to send for `crossOriginIsolated` to be true in the page.
// The third is for the page's own files as they are loaded into its
// documents and workers, which the second then requires of every one.
const isolation = isolate
  ? {
      "cross-origin-opener-policy": "same-origin",
      "cross-origin-embedder-policy": "require-corp",
      "cross-origin-resource-policy": "same-origin",
    }
  : {};
const overlay = new Map(
  rest.map((pair) => {
    const at = pair.indexOf("=");
    if (at < 1) {
      console.error(`serve: expected served/name=file, got ${pair}`);
      process.exit(2);
    }
    return ["/" + pair.slice(0, at).replace(/^\/+/, ""), resolve(pair.slice(at + 1))];
  })
);

const types = {
  ".html": "text/html; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".jsonl": "text/plain; charset=utf-8",
  ".txt": "text/plain; charset=utf-8",
  ".wasm": "application/wasm",
  ".onnx": "application/octet-stream",
  ".parquet": "application/vnd.apache.parquet",
  ".map": "application/json; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".ico": "image/x-icon",
  ".woff": "font/woff",
  ".woff2": "font/woff2",
  ".ttf": "font/ttf",
  ".eot": "application/vnd.ms-fontobject",
  ".webmanifest": "application/manifest+json",
};

const answer = (request, response) => {
  const url = new URL(request.url, "http://localhost");

  if (request.method === "POST" && url.pathname === "/digest") {
    const chunks = [];
    request.on("data", (chunk) => chunks.push(chunk));
    request.on("end", () => {
      writeFileSync(digestPath, Buffer.concat(chunks));
      console.log(`wrote ${digestPath}`);
      response.writeHead(200, { "content-type": "text/plain" }).end(digestPath);
    });
    return;
  }

  // A second door, for something too large to hand back through the driver:
  // `/keep/<name>` is written beside the digest, as `<digest path>.<name>`.
  const kept = /^\/keep\/([A-Za-z0-9._-]+)$/.exec(url.pathname);
  if (request.method === "POST" && kept) {
    const chunks = [];
    request.on("data", (chunk) => chunks.push(chunk));
    request.on("end", () => {
      const where = `${digestPath}.${kept[1]}`;
      writeFileSync(where, Buffer.concat(chunks));
      console.log(`wrote ${where}`);
      response.writeHead(200, { "content-type": "text/plain" }).end(where);
    });
    return;
  }

  const path = url.pathname === "/" ? "/index.html" : url.pathname;
  const laid = overlay.get(normalize(decodeURIComponent(path)));
  // Keep the request inside the served directory.
  let file =
    laid ?? join(root, normalize(decodeURIComponent(path)).replace(/^(\.\.[/\\])+/, ""));
  if (!laid && !file.startsWith(root)) {
    response.writeHead(403).end("outside the served directory");
    return;
  }
  let size;
  const sized = (one) => {
    const stat = statSync(one);
    if (!stat.isDirectory()) return stat.size;
    // A directory is its index, as on any static host.
    file = join(one, "index.html");
    return statSync(file).size;
  };
  try {
    try {
      size = sized(file);
    } catch (error) {
      if (!spa || extname(path) !== "") throw error;
      file = join(root, "index.html");
      size = sized(file);
    }
  } catch {
    response.writeHead(404).end("not found");
    console.log(`404 ${path}`);
    return;
  }
  response.writeHead(200, {
    "content-type": types[extname(file)] ?? "application/octet-stream",
    "content-length": size,
    // The model is 157 MB and the page is reloaded often while measuring.
    "cache-control": "no-cache",
    ...isolation,
  });
  createReadStream(file).pipe(response);
  console.log(`200 ${path} (${size} bytes)`);
};
(tls ? createSecureServer(tls, answer) : createServer(answer)).listen(port, host, () => {
  console.log(`serving ${root} at ${tls ? "https" : "http"}://${host}:${port}/${isolate ? ", isolated" : ""}`);
});
