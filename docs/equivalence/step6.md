# A world in a folder

**Headline: a browser saves what it was built from, and what was made in
it, to a folder; another browser is built from that folder with no host
asked for data. RUN**

Step 6 of the plan's order from 2026-12-07, the last of it. The other half
of the step, a link copied from the amnesic view, was done with the first
screen ([first_screen.md](first_screen.md)).

## What a folder is

| File | What it is | The same thing elsewhere |
|---|---|---|
| `manifest.json` | the datasets saved, and their files by hash | what a data host serves |
| `chunks/<sha256>` | every chunk of those files | what a data host serves |
| `profile.json` | which were enabled, and what a search starts from | what a link carries |
| `session.amnesic.json` | the session | what Save session writes |

The first two are a source's layout (`amnesic/data.mjs`), so a folder on a
disk, the same folder behind any static host and the public bucket are one
format. The manifest is the part of the page's own that the configuration
uses, with its chunks beside it: a folder lists what it holds and nothing
else.

## Saving

The amnesic view, under "This session's configuration": **Save to a
folder**. The chunks come out of the browser's own store, where they were
put when fetched, and each is hashed again on its way out. A chunk the
folder already has, whole, is not written again, so saving twice to one
folder costs the session and the two small files.

Writing a folder needs the File System Access API, which Chromium has and
Firefox and Safari do not. There the button is disabled and says why.

## Loading

The first screen: **Or build it from a folder saved from this page**. A
folder input, which every browser has. A chunk's name is its hash, so the
files are taken by name and where in the folder each sat does not matter.

The folder's manifest and profile take the place of the page's and the
link's, and the screen is the same screen: what the folder holds, what was
ticked, to be changed and approved. Then the folder is the one *source*.
The worker's fetch answers the folder's addresses from its files and
everything else is the path a host's bytes take: hashed, refused by name if
they are other bytes, kept in the browser's store. The session is merged in
as a loaded file is. No host is asked for data, and none is fallen back to.

The application still comes from its host, or from the browser's cache of
it. A folder holds data and not code, as a link names data and not code.

## What was measured

RESULTS

## What is not covered

- **The browser's own dialogs.** A driver cannot press the folder picker
  or the folder input. The page's functions behind each are what is driven;
  the files reach the second browser through the test's server, read into
  `File`s, and not from a disk.
- **Firefox and Safari**, loading. Nothing here is Chromium's but the save.
- **A folder from another build.** A later visit goes straight through
  from the browser's store only while the page's own manifest names the
  same files. After a deploy that changes a dataset, the folder has to be
  chosen again, and the screen shows the page's own offer first.
- **A folder behind a static host, as a mirror.** It is the layout; no
  visit was made to one.
- **A large world.** 236 MB was saved and read. `reaxys` with its counts
  is 474 MB, `pistachio` more; the files are held by the page as `File`s
  and read a chunk at a time, and that was not measured at a gigabyte.
- **A disk with no room.** Found on the way: with 2.6 GB free the browser
  refused the application's cache with "network error". The page said what
  the browser said, which does not say the disk is full.

## How to re-run it

```
nix flake check                      # amnesic-data-check holds the folder's own rules
CHROMIUM=/path/to/chromium nix run .#browser-hosted -- answers.json
nix run ./verify# -- experiment run askcos verify/experiments/hosted_site.py
```
