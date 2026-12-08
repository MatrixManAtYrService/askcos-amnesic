# The amnesic view

> **Times.** Any time on this page taken on the fermenter before 2026-12-08
> is slow by about seven times: its CPU was held at 500 MHz
> ([the index](README.md#times-taken-on-the-fermenter) says what was
> measured). Laptop times and every agreement result stand.

**Headline: in headless Chromium on the reference machine, the view's own
buttons did what its panels say: a 4.4 GB template set was refused until
allowed, a loaded file merged with the page's work, a file made against
other data was named, forgetting left nothing behind, and a debug
recording came out as files the comparison with upstream reads. Five
claims, all confirmed. The first run of its driver, on a laptop, found one
fault, since fixed.**

[session.md](session.md) is about the file. This page is about the controls
around it. Upstream has no counterpart to any of them, so nothing here is
compared with upstream: each claim is the page against what the page says
it does.

## What is there

| Panel | What it does |
|---|---|
| Session | Save (gzipped), Load (either form), Forget by table or everything |
| Datasets | each template set's download and measured memory; the permission a heavy one waits for; Forget its answers |
| Planner settings | the template set and iteration bound a search starts from, as the frontend saved them; Apply puts back the build's defaults for the two chosen |
| Debug recording | Start, Stop, Save: every request of the gateway and every question put to a module, with its answer or failure |
| What this build answers | upstream's 35 startable modules by upstream's names, 6 here and 29 not; requests refused, with why |
| the bar | a refusal's reason, over either view, until the same path is answered |

A top-level visit to any of the frontend's addresses goes to the shell at
that place, so the bar is always there; `#alone` keeps the frontend by
itself.

## The claims

Run 90, x86_64, headless Chromium, the real buyables catalogue, commit
`e7392b7`, driver `nix/frontend/drive_view.js`.

| | What it says | Result |
|---|---|---|
| a heavy template set waits to be allowed | asked first: 422 naming the set and its cost, only the replay part loaded, the reason on the bar. After the Datasets panel's button, the same question is answered | ✅ pistachio; answered 57.1 s after allowing, model fetch and session included; the bar back to "ready" |
| a loaded file is merged with the page's own work | every row of the file and every row the page held is there afterwards | ✅ 5 from the file, 1 of the page's own, 6 after |
| a file made against other data is named | the same file, saying another hash for a template set, loads and the set is named | ✅ `bkms_metabolic` named |
| forgetting leaves nothing behind, and nothing pointing at it | after Forget everything the page holds nothing; a file saved before brings every row back; after forgetting the expansions no search or result is left | ✅ 5 of 5 rows back; by set 1, then 5, none dangling |
| a debug recording is a file the comparisons read | what was asked while recording is in it and nothing from before or after; `live.read_callees` reads its expansions | ✅ 3 requests and 2 expansions; all eight kinds of callee; 0.04 MB |

Also read back and not a claim: Apply set the saved iteration bound to 7
and back to 30.

## What the driver found

On a laptop, before run 90: Forget everything, then load the file saved a
minute earlier, and nothing came back ("5 operations, 0 new here").
Forgetting was a delete operation, and in a merge a later delete beats an
earlier write. Forgetting now drops the row from the store with no trace.
Deleting a result from the frontend is still a delete, saved as one, and
does win over an earlier file.

## Why the checks can fail

- The fourth claim was refuted by the fault above, in the driver's first
  run.
- The first is refuted by any status but 422 before allowing, by anything
  loaded beyond `replay`, or by no answer after.
- The fifth counts requests: one made before Start or after Stop appearing
  in the file refutes it, as does the 501 losing its reason.
- `verify/tests/test_debug.py` covers the reader: an expansion asked twice
  written once, a search's expansions among the callees, and a file of
  another format or version refused.

## What is not covered

- **Since run 90, on a laptop only:** the gzipped Save and its Load; the
  list of upstream's modules as drawn.
- **The file picker and the download.** The driver hands Load a text and
  reads the recording from the page.
- **The allocation probe refusing.** Chromium grants both blocks.
- **A tab's recording laid beside upstream's answers** for the same
  molecules, which is what the recording is for.
- **Two people.** A merge here is one page and its own earlier file, not
  two sessions that both changed.
- The dataset switch's licence tiers; the frontend's own Strategy Settings
  panel; any browser but Chromium.

## How to re-run it

```
nix run ./verify# -- experiment run askcos verify/experiments/amnesic_view.py
nix run .#amnesic-site      # then http://127.0.0.1:8096/, the amnesic button
nix run ./verify# -- debug-recording <recording.json> <new dir>
```
