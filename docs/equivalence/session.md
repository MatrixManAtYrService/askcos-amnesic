# A session saved, the tab closed, the session loaded

**Headline: RUN75-HEADLINE**

[frontend.md](frontend.md) ran upstream's frontend on the page's runtime and
noted that a reload forgets everything. This page is about what remembers:
one file, saved and loaded by the page's one user. Upstream's stack is not
asked anything here.

## What replaces what

| Upstream | Here |
|---|---|
| a results database that outlives the browser | nothing outlives the tab. The user saves one file (`amnesic/state.mjs`) and loads it later, or sends it to someone who does |
| a saved result, stored whole | a row naming a recording; reading it replays the recording with the planner crates alone |
| services that are up before anyone asks | a runtime loaded in parts, each when something first needs it (`assembleLazily` in `web/runtime/assemble.mjs`) |
| the frontend as the whole page | the frontend in a frame, under a bar that switches to a second view (`amnesic/shell.mjs`, served at `/amnesic/`) |

## The shell

The page at `/amnesic/` is a bar and two views.

- **askcos**: upstream's frontend, in an iframe, as built for
  [frontend.md](frontend.md). Its boot script finds the runtime on the
  parent page instead of starting one.
- **amnesic**: Save session, Load session, and four read-only panels: which
  parts of the runtime are loaded, what the recording holds, the work done,
  and what this build answers and does not.

The runtime belongs to the shell, so a search made in one view is in the
store the other saves. The frontend's address is mirrored into the shell's
`#` fragment, so reloading the shell returns to the same page of the
frontend. The frontend served at `/` without the shell still works as in
stage 4, with a runtime of its own.

## The runtime in parts

| Part | What it loads | First needed by |
|---|---|---|
| replay | the seven planner crates and the gateway's chemistry module | the page starting; showing a saved result; drawing |
| catalogue | DuckDB and the buyables Parquet | a price lookup or the list of sources |
| scoring | the planners' chemistry and the SCScore model | the frontend's SCScore call |
| live | the template model, the filter, and both of the above | a search or a one-step expansion |

A page that only shows what was saved never loads the live part. The
experiment's second claim is that statement.

## Loading merges

A loaded file's rows are added to what the page already holds, row by row,
the later writer winning; into a fresh page it is simply the file. A session
is shared whole. To share something small, start from a blank page, build
it, and save that.

A file records which datasets it was made against. Whether they are the
ones this page holds can only be said once the page has loaded its own, and
loading a file must not be what makes it fetch a model. So the page says
nothing about staleness until the live part is in, and names the datasets
that differ after.

## The claims

RUN75-CLAIMS

## The bound

There is none. What the second browser shows is compared with what the
first showed as text, and the two stores by content digest.

## What it cost

RUN75-COST

## Why the check can fail

- If the first browser finishes no search, or the second is not empty
  before it loads, the first claim is undecided.
- A different line of text in the Tree Explorer, a different result id or
  tree count, a different digest, or no structure drawn after loading
  refutes it.
- The second claim is refuted if `live` is among the parts the second
  browser reports as loaded. The list comes from the worker that does the
  loading.

`nix/live/gateway_check.mjs` checks under node that a saved file replays,
crates only, to the digest the store held; that a file of another format,
version or dataset schema is refused; and that a file made against a
dataset of another hash is read and named as stale.

## What is not covered

- **The buttons themselves.** The driver calls the functions the Save and
  Load buttons call. The download and the file picker were used by hand in
  Chrome on a laptop and are not in the experiment.
- **A merge.** The second browser is empty when it loads. A file loaded
  into a page that has done work of its own was not run on the fermenter.
- **A stale file in a browser.** A session made against another catalogue
  or model was loaded only in the node check.
- An Interactive Path Planner network. One-step expansions are in the file
  and replay; the network drawn from them is the frontend's own state and
  is not saved.
- The frontend's settings, which stay in the browser's `localStorage`.
- Any browser but Chromium.

## How to re-run it

```
nix run ./verify# -- experiment run askcos verify/experiments/session_survives.py
nix run .#amnesic-site            # then open http://127.0.0.1:8096/amnesic/
```

`nix run .#browser-session -- save <answers.json> ...` and `... load
<answers.json> <session.json> ...` are the two halves alone, on Linux.
