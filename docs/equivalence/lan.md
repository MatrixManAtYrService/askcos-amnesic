# One bundle, served to another machine

> **Times.** Any time on this page taken on the fermenter before 2026-12-08
> is slow by about seven times: its CPU was held at 500 MHz
> ([the index](README.md#times-taken-on-the-fermenter) says what was
> measured). Laptop times and every agreement result stand.

**Headline: the whole site, served over HTTPS with the isolation headers
from the fermenter, was opened by a browser on a laptop on the same network
with every name made unresolvable. It ran a search, saved, and in a fresh
browser loaded and showed the same 200 trees to the same digest. The page
was a secure context, cross-origin isolated, and asked nothing of any other
host in 456 requests. Getting there took two fixes: a font upstream's
frontend fetches from Google, and structures not drawn on a first visit. A
person with a second laptop and the cable out has not done it yet.**

Upstream's stack is not asked anything here. This page is about whether a
directory of files and a host that can send three headers are enough for a
machine that did not build them.

## What replaces what

| Upstream | Here |
|---|---|
| nginx in front of a gateway and its services | any static host. The one used is `nix/browser/serve.mjs` with `--tls`, `--isolate` and `--host` |
| a deployment with a public name and a certificate | a certificate made for an address on a private network, under an authority that exists only in one directory (`lan-cert`) |
| fonts from Google's font service | the six Roboto weights the frontend names, in the bundle |

## What a host has to do

- **Serve the directory**, with `application/wasm` for `.wasm`, a script
  type for `.mjs`, and `index.html` for a path that names no file (the
  frontend keeps its place in the address).
- **Serve it over HTTPS**, unless it is opened at `localhost`. From another
  machine a page on plain HTTP is not a secure context: no service worker,
  so no structure is drawn, and no isolation whatever the headers say.
- **Send three headers on every response**, if isolation is wanted:
  `Cross-Origin-Opener-Policy: same-origin`,
  `Cross-Origin-Embedder-Policy: require-corp`,
  `Cross-Origin-Resource-Policy: same-origin`.

Nothing in this build needs isolation today: ONNX Runtime is held to one
thread so that every float is the same float under node and in a tab. The
headers were sent to find out whether the page survives them, which it
does, frame, workers and DuckDB's own worker included.

## What it turned up

- **Upstream's frontend asks Google for its font** when it starts
  (`src/plugins/webfontloader.js`). Under the isolation headers the browser
  refuses the answer, and with no internet there is none. The build now
  copies Roboto's six weights into the bundle and gives the loader nothing
  to load (`nix/frontend/default.nix`, `web/frontend/fonts.css`). This is
  the only address outside the site that the frontend asked for on the
  pages driven.
- **A first visit drew no structure.** The frontend registers its service
  worker once its page has loaded, and asks for its first drawings before
  the worker is in control. [frontend.md](frontend.md) listed this as not
  covered; over a network, loading a saved session in a fresh browser hit
  it every time. The shell now registers the worker itself and makes the
  frontend's frame only when the worker is active
  (`web/shell/main.mjs`). The frontend opened without the shell, at `/`,
  still has the gap.
- **The laptop search that took 93 s** ([session.md](session.md)) took 15 s
  on the same laptop in a headless browser with no extension attached. The
  debugger explanation stands.

## The check

At commit `a06c2cd`. The server is `lan-serve` in the fermenter's VM, with
the real buyables catalogue, reached at the address of the VM's host. The
browser is Chromium 155 on an arm64 laptop on the same network, headless,
with a throwaway profile, driven by `lan-drive`: the driver and script of
[session.md](session.md), pointed at an origin somebody else serves.

Two things make it more than opening a page:

- **No name resolves.** The browser is started with every hostname mapped
  to "not found", so only the server's address reaches anything.
- **Every request is listed.** The driver records each address asked for by
  the page, its frame and its workers, and reports any not under the
  origin.

| | What it says | Result |
|---|---|---|
| the page is what a visitor's would be | a secure context, cross-origin isolated in the shell and in the frontend's frame, with the service worker in control | ✅ all four, in both browsers |
| nothing comes from anywhere else | no request to another origin | ✅ 0 of 456 in the first browser, 0 of 377 in the second |
| a cold search works | Build Tree for ethyl acetate from the Tree Builder finishes and the Tree Explorer shows it with structures | ✅ "Discovered 200 trees after exploring 4300 total chemicals and 4631 total reactions", 3 drawn |
| a saved one works in a fresh browser | the second browser, empty, loads the file the first saved and shows the same, with no model | ✅ the same text, 3 drawn, digest `60f863c1ab8b` in both; loaded `catalogue`, `replay`, `scoring` |

The same run before the service-worker fix showed the same text and digest
and drew nothing after loading.

## What it cost

On the laptop, with the files coming over the network from the VM:

- **Page ready:** 0.35 s.
- **The cold search:** 59 s from the button to a finished job. Of that,
  10.5 s is the 160 MB model arriving, 4.6 s DuckDB starting and 0.9 s the
  ONNX session.
- **The saved one:** 4.4 s from the file to the result on the screen.
- **The session file:** 14.1 MB for this one search.
- **The bundle:** 316 MB, uncompressed.

## Why the check can fail

The driver fails if the browser cannot open the page, naming the network
error; it reports a page that is not isolated or has no service worker; and
it lists what was asked of other origins. Before Roboto was bundled it
listed `fonts.googleapis.com`. Before the service-worker fix the second
browser reported no structure drawn.

## What is not covered

- **A person, a second laptop, and the cable out.** The browser here was
  driven, and the internet was made unreachable by name inside the browser,
  not by unplugging anything. A request to a bare address would not have
  been stopped, though it would have been listed.
- **Trust as a visitor gets it.** The driver's profile is told the
  certificate's key. A person's browser needs the directory's `ca.pem`
  installed; clicking through the warning is not enough for a service
  worker.
- Any page of the frontend but the Tree Builder, the results list and the
  Tree Explorer. Another page may ask another host for something.
- A second visit: the frontend's service worker caches its files, and a
  returning visitor after a new build was not tried.
- Compression, range requests, a real web server, a public name.
- Installing it as an application.
- Any browser but Chromium.

## How to re-run it

On the machine that serves:

```
nix run .#lan-cert -- <dir> <address the page will be opened at>
nix run .#lan-serve -- <dir> [port] [catalogue.parquet]
```

On another machine on the network, with any Chromium-family browser:

```
nix run .#lan-drive -- <browser binary> https://<address>:<port> "$(cat <dir>/spki.txt)" save answers.json
nix run .#lan-drive -- <browser binary> https://<address>:<port> "$(cat <dir>/spki.txt)" load loaded.json
```

`nix run .#bundle -- <new directory> [catalogue.parquet]` writes the site
as plain files for some other host.
