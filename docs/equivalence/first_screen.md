# The first screen, and a link that carries a configuration

**Headline: a visitor is shown what the page would fetch, from which host
and on what terms, before any of it is fetched. Approved, it is fetched,
checked and kept; from then on the page asks no host for anything, and a
search answers with both hosts stopped. A link carries a configuration in
its fragment: one asking for `reaxys`, upstream's guest default, opens to a
planner that answers with it. Checked on a stand-in for the two hosts, and
then on the real ones.**

Step 4 of the plan's order from 2026-12-07. Before it, the hosted page
began fetching when a question first named a set, with nothing in front and
no terms shown. A second visit still asked the app's host for the runtime's
code, so it could not run with no network.

## What was built

| | |
|---|---|
| `amnesic/profile.mjs` | A *profile*: the template sets enabled, what a search starts from, and optionally a manifest by address and hash. `#profile=<base64url>` in a link's fragment, which a browser sends to no host. A key it does not know is refused, so a link cannot come to name code |
| `web/shell/init.mjs` | The first screen. Each template set with its download, the memory a page with it was measured at, its terms, what it was derived from and the hosts it would come from; the filter, scorer and catalogue, always fetched; the application and the runtime. Approve fetches all of it with progress per item; Run opens the application and points at the way back |
| `data.keep(path)` | A file fetched into the browser's store, checked, and held nowhere else: everything approved arrives before any question, without a model being loaded to get it |
| `amnesic-files.json` | Written by the build: the runtime's code, the shell, and what the frontend's own service worker leaves out (the icon font, Roboto, the drawer's template library), with one hash over all of it. The page puts these in a cache on approval and the service worker answers from it. A cache of another build is dropped before anything is read from it |
| the amnesic view | "This session's configuration": a link to it, and Choose again |

A bare visit is offered the template sets whose tier is `open`
(`bkms_metabolic`). What is approved is remembered in the browser, so a
second visit, or a second click on the same link, goes straight through; a
link asking for something else is shown again. A set that was not approved
is known to the page and refused by name, with its terms, until it is
allowed in the amnesic view.

## The claims

Run 106 on the fermenter, at `bf0e436`, headless Chromium, five visits to a
stand-in for the two hosts (the app under `/askcos-amnesic/` on one port,
the data on another). All six confirmed.

| Claim | Result |
|---|---|
| Nothing is fetched until it is approved | ✅ a bare visit was offered `bkms_metabolic`; before approval 20 requests and 197 kB, all to the app's host, none to the data's, nothing kept. Approved: 10 chunks and 229 MB of data, 33 MB of application, 63 MB of runtime |
| Unplugged after Run, a search still answers | ✅ both hosts stopped once the page had run: one step gave 2 precursors, a search 119 chemicals (0 routes, as with the hosts up), all 10 chunks read from origin storage; the frontend loaded and drew a structure through its worker; the link in the amnesic view reads back as what was approved |
| A link to upstream's guest defaults opens to a working planner | ✅ the screen offered `reaxys` alone; approved, 319 MB of data; with both hosts stopped, 26 precursors and a search of 69 chemicals with `reaxys`, which is what a search starts from, at 30 iterations |
| A second visit fetches nothing | ✅ the data's host stopped: straight through with no approval asked, the same answers, 229 MB from origin storage, no request to any other origin (120 requests against the first visit's 527) |
| A chunk altered on the host is refused by name | ✅ other bytes for chunk 1 of `model/bkms_metabolic/model.onnx` refused naming the host that served them; taken from the honest host, and the search answered |
| With no honest host, Run is not offered | ✅ the screen stopped at the file, the chunk and the host, and offered no Run |

The same five visits passed on a laptop with Brave before the run, and the
same flow was gone through by hand in Chrome: ticking `reaxys`, approving,
stopping both servers, pressing Run, one step with `reaxys` (204
precursors for ibuprofen); then a full reload of the page with both servers
still stopped, which started from what was kept and answered again.

## On the real hosts

2026-12-09, headless Brave on a laptop against
`https://matrixmanatyrservice.github.io/askcos-amnesic/` and the R2 bucket,
the build of `54a857c`. Three visits, each passing.

| Visit | Result |
|---|---|
| A bare visit, a fresh browser | offered `bkms_metabolic`; before approval 20 requests and 68 kB, all to the app's host, nothing kept. Approved and run: one step 2 precursors, a search 119 chemicals, the frontend loaded and a structure drawn, the link reads back as approved |
| The same browser again, with no name resolving, the app's host included | straight through with no approval asked; the same answers; 117 requests, none to any other origin, all answered from what the browser kept |
| The `reaxys` link, a fresh browser | offered `reaxys` alone; approved and run: 26 precursors, a search of 69 chemicals, with `reaxys` what a search starts from at 30 iterations |

A real host cannot be stopped mid-visit as the stand-in's can, so the
second visit takes the network away for the whole of it instead
(`headless.mjs --no-network`), which is the harder case: the page has to
open from what was kept, not only go on.

That visit found one fault, since fixed: with no host, the shell could not
read the list of what it holds, and the screen said of the runtime "not
kept: it is asked of its host as it is used" while running from the kept
copy. The list is now kept with the rest. Checked on a laptop against a
served build, then with the server stopped, and after the push on the live
site: a fresh browser, then the same one with no network, which now says
"kept".

Not done on the real hosts: the altered chunk (step 3 did it there, through
a stand-in for the bucket's name, and the code that refuses is the same).

## The buyables, a checkbox each

Added 2026-12-09. Until then the hosted site's buyables were a six-row
fixture, so every price was 0 and every ranking in another order than
MIT's (lines 4, 5 and 9 of [guest.md](guest.md)).

The catalogue is built by the site's own build, from the four files
upstream seeds its collection from, by the conversion that was checked
against that collection row for row ([pricer.md](pricer.md)). It is then
cut a vendor a file. That is exact and not an approximation: upstream's
`_id` is a hash over the compound and the vendor, so no vendor's row
replaces another's, and the collection is the vendors' rows put together.

| On the screen | Shown in the application as | Rows | Download |
|---|---|---|---|
| `chemspace` | CS | 229,788 | 1.8 MB |
| `mcule` | MC | 214,868 | 2.1 MB |
| `labnetwork` | LN | 156,990 | 1.3 MB |
| `emolecules` | EM | 103,189 | 0.8 MB |
| `sigma_aldrich` | SA | 20,290 | 0.2 MB |
| `chembridge` | CB | 14,594 | 0.1 MB |

739,719 rows, the number MIT's status page reports. All six are ticked on
a bare visit. A profile names the ones it wants (`catalogues`); one that
names none means all of them, so the `reaxys` link of step 4 is unchanged.
Unticked, a vendor's file is not fetched and its rows are not read; with
none ticked the screen says a search will find no route, and allows it.

Run 107 on the fermenter, at `e4f9a25`: a seventh claim beside the six
above, which were judged again and confirmed, as were the four earlier
browser experiments (runs 108 to 111).

| Claim | Result |
|---|---|
| The buyables are the vendors', and a visitor chooses among them | ✅ all six ticked: sources CB, CS, EM, LN, MC, SA; acetamide 0.2 and 4-aminophenol 1 a gram, which is what MIT shows a guest; the search that found no route over the fixture finds 4. By a link ticking Sigma-Aldrich alone: source SA only, acetamide 1 a gram, no other vendor's file fetched, a search with 2 routes |

On the real hosts, 2026-12-10, the build of `6c99eb3`, headless Brave on a
laptop, a fresh browser each:

| Visit | Result |
|---|---|
| A bare visit | all six approved; 15 chunks from the bucket; sources CB, CS, EM, LN, MC, SA; acetamide 0.2 (MC), 4-aminophenol 1 (LN), ethanol 14 (SA) a gram; a search with 4 routes |
| The Sigma-Aldrich link | `sigma_aldrich` alone approved; 10 chunks, no other vendor's; source SA; acetamide 1 a gram; a search with 2 routes; the link reads back the same |

What it does not do:

- **Change the choice without the first screen.** Choose again, in the
  amnesic view, is the way; there is no switch for a vendor in a running
  page as there is for a template set.
- **The site a run drives.** It keeps the fixture and is handed the run's
  own catalogue as one file, as before, so the agreement experiments read
  what they read.
- **A lookup's order at a tie.** Two vendors at the same lowest price: which
  is named is the order of the files, as it was the order of the rows. The
  comparisons leave ties out on every arm ([pricer.md](pricer.md)).
- **Terms.** The vendors published none. The screen says so on each row.
  Mirroring what upstream's hosted instance answers from was the user's
  decision, 2026-12-09.

## Precedent counts, a checkbox each

Added 2026-12-10 ([step5.md](step5.md)): upstream's historian, a file a
corpus. BKMS's (0.1 MB) is ticked on a bare visit; Reaxys's (148 MB) is a
tick or a link away. A profile names them (`precedents`); one that names
none means the ones anybody may use. A search may also start by the clock:
`start.iterations` null.

## What "asks no host" means, and what it leaves out

Both test hosts stop answering the moment the page has run
(`serve.mjs --unpluggable`: one POST and every socket is closed), so the
claim is not a count of requests but that nothing after Run needed one.
Three things are outside it:

- A browser checks by itself whether a site's service worker script has
  changed, when a page of the site is opened. With no host that check fails
  quietly. It carries nothing about what was done.
- A set allowed later, in the amnesic view, is fetched when first asked.
  That is a request, made because the visitor asked for more.
- A browser that gives the page no storage (a private window may not) is
  told so on the screen: the data is then fetched when first needed, and
  again after a reload. Covered by the node check, not by a browser.

## What it found

- **`localStorage` is not written out by a browser that is killed.** The
  driver ended each visit with SIGTERM, and the second visit found the data
  kept (written straight to disk) and the approval forgotten. A real
  browser closes; the driver now asks it to (`Browser.close`) when its
  profile is to be used again.
- **The frontend's own service worker keeps scripts, styles, pages and
  pictures, and not fonts.** Unplugged, every icon was an empty box. They
  were always fetched from the host, on every visit; nobody had looked with
  the host gone.
- **The frontend is MIT-licensed**, which the screen says. (A first draft
  said otherwise from memory; it was checked against upstream's LICENSE.)

## Regression

Every browser experiment now passes the first screen before it does
anything else, so the four that existed were run again at `bf0e436`, and
each confirmed every claim it had confirmed before.

| Run | Experiment | Result |
|---|---|---|
| 102 | `amnesic_view` | ✅ 5 of 5 |
| 103 | `tree_builder_in_tab` | ✅ 4 of 4: One Step, 148 precursor sets; the Tree Builder, 200 trees over 3,932 chemicals |
| 104 | `session_survives` | ✅ 2 of 2 |
| 105 | `tab_search_matches` | ✅ 2 of 2: all 12 searches the same in the tab and under node |

The first attempt at this (run 100) did not finish. Two of the drive
scripts waited for the shell with a probe that returned the shell's `ready`
promise; returned from an `async` function, a promise is waited for, and
since this step `ready` waits for the approval the script was about to
give. The page was sound: approved by hand over the debugging port, it went
straight through. The driver then gave up after ten minutes, and its server
and browser outlived it and held the run "running" for a night. The probe
now returns a boolean, and the driver ends what it started whenever it
exits.

## Why the checks can fail

- `nix flake check` runs 32 cases under node with no network
  (`nix/data/check.mjs`): a profile that says more than a profile is
  refused, as is a manifest reference with more than an address and a hash;
  a profile survives its link; a set the manifest lacks is dropped and
  named; keeping asks no host for what is kept, and fails by name against a
  host serving other bytes.
- The run's first attempts refuted two things before they were fixed: the
  second visit was asked to approve again (the lost `localStorage`), and a
  search was refused over an option the drive script had misnamed.
- The altered-alone visit is the same screen failing: it stops with the
  file, the chunk and the host, and offers no Run.

## What is not covered

- **A manifest named by a link.** A profile can carry one, the worker
  fetches it and refuses it unless it hashes to what the link says, and the
  node check covers the profile's side. No browser has followed such a
  link.
- **Modules as checkboxes.** The plan's screen lists modules too. This
  build's modules are not switchable, so the screen lists data and
  settings; the modules are in the amnesic view as before.
- **Any browser but Chromium's family**, and a private window.
- **A search by the frontend's own buttons, unplugged.** The run asks the
  page's dispatcher and loads the frontend; the hand check pressed the
  buttons.
- **Memory.** The screen shows what was measured in step 1; nothing is
  measured on the visitor's machine beyond what the browser reports of it.
- **How long approval takes on an ordinary connection.**

## How to re-run it

```
nix flake check
CHROMIUM=/path/to/chromium nix run .#browser-hosted -- answers.json   # a laptop
nix run ./verify# -- experiment run askcos verify/experiments/hosted_site.py
```
