# A session saved, the tab closed, the session loaded

> **Times.** Any time on this page taken on the fermenter before 2026-12-08
> is slow by about seven times: its CPU was held at 500 MHz
> ([the index](README.md#times-taken-on-the-fermenter) says what was
> measured). Laptop times and every agreement result stand.

**Headline: a search made in one headless Chromium was saved as a file;
a second Chromium, started from nothing, loaded the file and showed the same
200 trees with structures drawn, to the same digest, without ever loading
the template model or the filter. It took 22 s where the search took 432 s.
Nothing differs.**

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
  and what this build answers and does not. Since run 77 it also has
  these, which [view.md](view.md) is about:
  - **Forget**, by table, by template set, or everything. A search goes
    with any expansion it was told and a result with its search. The rows
    leave the store without a trace, so a file saved earlier brings them
    back; a delete, which is what removing a result in the frontend is,
    is saved and wins over an earlier file.
  - **Datasets**: each template set's download and measured memory, and
    the permission a heavy one waits for ([pistachio.md](pistachio.md)).
  - **Planner settings**: the template set and iteration bound a search
    starts from, as the frontend saved them, with a warning when they name
    a set the build does not hold; Apply puts back the build's defaults
    for the two chosen.
  - **Refusals**: a refused request's reason is on the bar and listed.
  - **Debug recording**: off unless started. While on, every request the
    frontend makes of the gateway and every question the gateway puts to a
    module is kept with its answer, refusals and failures included.
    `askcos-verify debug-recording <file> <dir>` writes it out as
    `callees.jsonl`, `answers.jsonl`, `searches.jsonl` and `calls.jsonl`,
    the first three in the formats the comparisons with upstream read.

The runtime belongs to the shell, so a search made in one view is in the
store the other saves. The frontend's address is mirrored into the shell's
`#` fragment, so reloading the shell returns to the same page of the
frontend. A top-level visit to any of the frontend's own addresses goes to
the shell at that place; `#alone` on the address keeps the frontend by
itself, as in stage 4, with a runtime of its own.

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

Run 77, x86_64, headless Chromium 158, the real buyables catalogue,
`bkms_metabolic`, target `CCOC(=O)CC(C)=O`, the seeded settings (1,000
templates, 30 iterations), commit `11be735`. Two runs of the driver
(`nix/frontend/drive_session.js`), each with a browser of its own and the
first gone before the second starts.

| | What it says | Result |
|---|---|---|
| a saved session shows its result again in a fresh browser | the second browser, empty before the load, shows the Tree Explorer text the first showed for the same result id, with structures drawn, and its store has the first's digest | ✅ "Discovered 200 trees after exploring 2915 total chemicals and 3210 total reactions" in both; 3 structures drawn after loading; digest `8dcac01e7bde` in both |
| showing a saved session takes no model | the second browser never loads the live part | ✅ it loaded `catalogue`, `replay` and `scoring`; the first loaded all four |

The digest is the one runs 73 and 74 reached for this search
([frontend.md](frontend.md)), from a page without the shell.

Run 75, at the commit before the driver's fix, decided nothing: the driver
asked the shell for its handle before the shell's script had set it, and
the page was reported as failed in its first second. Run 76 was stopped
unread, having been submitted from an uncommitted tree.

On a laptop in Chrome itself, with the buttons and the file picker, over
the fixture catalogue and ethyl acetate: search, Save, reload, Load, and
the Tree Explorer showed the same 32 trees with the same three parts
loaded.

## The bound

There is none. What the second browser shows is compared with what the
first showed as text, and the two stores by content digest.

## What it cost

On the fermenter's VM (run 77):

- **The page is ready in 0.5 s**, where the page of
  [frontend.md](frontend.md) took 15.4 s: 0.35 s for the gateway's
  chemistry and 0.15 s for the crates. The rest is paid when first used:
  DuckDB 10 to 12 s, the ONNX session 4.0 s, fetching the model 2.5 s, the
  template set 0.5 s, the planners' chemistry 0.4 s.
- **The search: 432 s** from the button to a finished job. Run 74's page,
  with everything loaded beforehand, took 416 s for the same search; this
  one's first search also pays for loading the live part.
- **Showing it again: 22.1 s** from handing the page the file to the result
  on the screen, of which DuckDB's start is 10.1 s. The frontend asks for
  prices and scores as it opens a result, which is why the catalogue and
  scoring parts load.
- **The session file: 7.1 MB** for the one search. Since then the Save
  button gzips it and Load reads either form: one 30-iteration search at
  1,000 templates on a laptop was 33.1 MB plain and 1.7 MB gzipped. Not
  re-measured on the fermenter.

A search on a laptop took 93 s in one hand test of this build where it had
taken 14 s. The numeric WASM (filter and model) was about six times slower
and RDKit's calls were not; node on the same machine was unchanged. The
test was driven through a browser extension holding a debugger on the tab,
which is the suspected cause and was not shown to be. Run 77's 432 s
against 416 s says the build itself did not get slower.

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
