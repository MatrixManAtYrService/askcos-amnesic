# The site as a public host would serve it

> **Times.** Any time on this page taken on the fermenter before 2026-12-08
> is slow by about seven times: its CPU was held at 500 MHz
> ([the index](README.md#times-taken-on-the-fermenter) says what was
> measured). Laptop times and every agreement result stand.

**Headline: served under a path, with no isolation headers and its data on
another origin, the page runs a search. A second visit with the data's host
stopped gives the same answers and asks no other origin for anything. A
host serving other bytes under a chunk's name is refused by name. All on
one machine: nothing has been put on GitHub Pages or in an object store
yet.**

This page is not a comparison with upstream. It is about where the page's
bytes come from, which upstream's deployment has no counterpart to.

## What replaces what

| Before | Now |
|---|---|
| the site at the root of one host | the same build under any path: the index page's `<base>` says where, and the router, the shell, the service worker and the fonts follow it |
| `model/`, `filter/`, `scorer/` and `catalogue.parquet` fetched by path from the page's host | a manifest beside the runtime listing each file as chunks of at most 64 MiB named by their sha256; a file's name is the hash of its chunk list (`amnesic/data.mjs`) |
| the page's host is the only place the data can be | *sources*: any address holding `chunks/<sha256>`. Tried in order; what one answers is hashed before it is used |
| every visit downloads everything | a checked chunk is kept in the origin's private storage by its hash, and read from there next time |
| a run's own catalogue laid over `catalogue.parquet` | a manifest with that file replaced, and its chunks (`manifest.mjs lay`): data the page names, not a file under another's name |
| one directory to host | `nix run .#host-site -- <app> <data> [base path] [data address]`: 101 MB of app with no file over 35 MB (DuckDB's engine, 34 MB), and 487 MB of data with no file over 64 MiB. `pistachio` is in neither |

## The claims

x86_64, headless Chromium, commit `3be7e5a`, run 93
(`verify/experiments/hosted_site.py`). The app at
`http://127.0.0.1:8090/askcos-amnesic/`, answered as GitHub's Pages answers
(a path that names no file gets `404.html` with a 404; nothing outside the
path is served). The data on port 8091, which is another origin, with
`access-control-allow-origin: *`. The catalogue is the six-row fixture.

| | Result |
|---|---|
| **The hosted page runs a search.** | ✅ under `/askcos-amnesic/`, not cross-origin isolated: one step of ethyl acetate (2 precursors) and a search of aspirin (119 chemicals). 10 chunks, 229 MB, all from the data's host. The frontend's router at `/askcos-amnesic/`, its service worker's scope the same, a structure drawn through that worker |
| **A second visit fetches nothing.** | ✅ the same browser profile, the data's host stopped: the same answers, 10 chunks and 229 MB from origin storage, no request to any other origin (108 requests in all against the first visit's 324) |
| **A chunk altered on the host is refused by name.** | ✅ a second data host with 64 MiB of zeros under the first chunk of `model/bkms_metabolic/model.onnx`, listed ahead of the honest one: "127.0.0.1:8092 served other bytes (67108864 bytes hashing to 3b6a07d0d404…, not 4ef36320810e…)", the chunk taken from the honest host, the search answered. With the altered host alone: the question fails with that sentence, naming the file and "chunk 1 of 3", and the set is not recorded as loaded |

The same four visits passed on a laptop with Brave before the run.

The earlier browser experiments were re-run on the new layout, since each
now reads its data through the manifest and its catalogue as laid data:
see "Regression" below.

## What it found

Each was a fault only under a path, and is fixed.

- Upstream's router was made with no base, so its routes were at the host's
  root. It is now given the page's `<base>`.
- Three addresses in upstream's source name the root (`/ketcher/dist/…`
  twice, `/results`), and so did this project's fonts, shell, boot script,
  footer link and the service worker's fallback list.
- The shell page asked for `/favicon.ico` at the root.

Upstream's own build was already relative (`base: "./"` in its
`vite.config.js`), which is why this was four substitutions and not a
second build.

## On the real hosts

2026-12-08, the app at `https://matrixmanatyrservice.github.io/askcos-amnesic/`
(GitHub Pages, build `1e1b714`) and the data in a Cloudflare R2 bucket at
its `r2.dev` address. Headless Brave on a laptop, driven as in run 93 but
at somebody else's page (`headless.mjs --origin`). By hand, not an
experiment on the fermenter.

| | Result |
|---|---|
| **The hosted page runs a search.** | ✅ one step, 2 precursors; a search, 119 chemicals; a structure drawn; the router's base under the path. 10 chunks, 229 MB, all from the bucket; 324 requests |
| **A second visit fetches nothing.** | ✅ the same profile, the bucket's name not resolving: the same answers, 10 chunks and 229 MB from origin storage, no request to any other host, 106 requests |
| **An altered chunk is refused by name.** | ✅ a fresh profile, the bucket's name answered from the laptop with zeros for the model's first chunk: "pub-….r2.dev served other bytes (67108864 bytes hashing to 3b6a07d0d404…, not 4ef36320810e…)", the question failing with file, "chunk 1 of 3" and host. The bucket itself was not altered; there is one source, so no honest host to fall back to |

The deploy found two things the stand-in had not: about twenty links
computed at the host's root, one of which a person clicked into GitHub's
404; and a first visit showing a white frame for about a minute while the
service worker fetched its 33 MB. The first is fixed; the second now says
what it is waiting for.

## Regression

Every page now reads its data through the manifest, and a run's catalogue
reaches it as laid data and not as a file put over another. So the four
browser experiments that existed were run again on the fermenter at
`aae8378`, and each confirmed every claim it had confirmed before.

| Run | Experiment | Result |
|---|---|---|
| 94 | `amnesic_view` | ✅ 5 of 5: `pistachio` waits to be allowed and then answers; a loaded file merges; a file made against other data is named; forgetting; the debug recording |
| 95 | `tree_builder_in_tab` | ✅ 4 of 4: One Step, 148 precursor sets; the Tree Builder, 200 trees over 3,932 chemicals; the 501 for an unported path; the state file replays to the page's digest |
| 96 | `session_survives` | ✅ 2 of 2: a saved session shown in a fresh browser, with no model loaded |
| 97 | `tab_search_matches` | ✅ 2 of 2: all 12 searches the same in the tab and under node; the state file replays to the tab's digest |

These serve the site at the root with the isolation headers, as before.
What they add here is that the real catalogue and `pistachio` (17 chunks)
come through the same fetch.

## Why the checks can fail

- `nix flake check` runs `data-check` (`nix/data/check.mjs`): 17 checks
  with no network, among them a host of other bytes, a host that is down,
  a kept chunk cut short, a store that refuses, and manifests that do not
  agree with themselves.
- The first laptop run of the driver showed the root-relative fonts as
  404s outside the path; the claim's wrapper reports any such line.
- The second visit's claim is "undecided" if the first asked no other
  origin, so it cannot be confirmed by a run in which nothing was fetched.

## What is not covered

- **A real host.** No Pages service and no object store has been used.
  What they add that the stand-in lacks: their own caching and compression,
  their real CORS configuration, a real certificate, and whatever limits
  they enforce. The stand-in's 404 and redirect behaviour is from GitHub's
  documentation, not observed.
- **Any browser but Chromium's family.** Origin storage is asked for by
  the File System API from a worker; Firefox and Safari have it, and were
  not tried. A private window may refuse, and then nothing is kept and the
  page still works; that path is covered only by the node check.
- **Eviction and quota.** A browser may drop what was kept; the next visit
  then downloads again. Not provoked.
- **A kept chunk is trusted.** It is hashed when fetched and checked only
  for its size when read back.
- **The manifest is the app's.** It is served with the code and trusted as
  the code is. A manifest named by a link, with its hash, is step 4.
- **With the app's host gone too.** The second visit still fetched the app
  (108 requests). Opening with no network at all needs the runtime's files
  in the service worker's cache, which they are not.
- **`reaxys` by this path.** It is in the hosted manifest (3 chunks of
  model) and was not asked for in these visits.
- **A redeploy under another path.** The service worker's list of files
  carries a revision for `index.html` from before its `<base>` was written.

## How to re-run it

```
nix flake check                       # data-check among the rest
CHROMIUM=/path/to/chromium nix run .#browser-hosted -- answers.json   # a laptop
nix run ./verify# -- experiment run askcos verify/experiments/hosted_site.py
nix run .#host-site -- ./app ./data /askcos-amnesic/ https://data.example/   # files to host
```
