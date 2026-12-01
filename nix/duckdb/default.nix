# DuckDB-WASM, pinned, with its npm dependencies bundled at build time.
#
# PLAN.md's phase 3 records the decision this exists to serve, made 2026-12-01:
# one query engine for all of the reference data, including the buyables, whose
# lookup is an exact match on one string column and would be happier with a
# hash map. Uniformity over bytes, and the optimisation is deferred rather than
# ruled out.
#
# **The bytes, so nobody has to guess.** `duckdb-eh.wasm` is 34 MB
# uncompressed, against 5.42 MB for the whole buyables catalogue. That is the
# cost the decision accepted, and it is paid once for every collection rather
# than once per collection.
#
# Three things make this more than a `fetchzip`:
#
# 1. **duckdb-wasm does not bundle Arrow.** Every one of its dist files imports
#    `apache-arrow`, which brings `flatbuffers`, `json-bignum` and `tslib`
#    with it. The
#    repo has no npm in its builds and does not want a lock file it cannot
#    verify, so the four packages are pinned individually by hash and esbuild
#    bundles them offline into one file per target.
# 2. **node and the browser load the engine differently.** duckdb-wasm's async
#    API runs it in a worker, which is what a page wants; its blocking API
#    needs no worker and is the documented node path. Both are built here --
#    `node` for the comparison arm that runs under node, `browser` for the
#    page -- and they are two targets rather than one because they are two
#    different entry points in the published package, not because the repo
#    wants two.
#
#    The split costs nothing where it matters: the SQL and the row handling
#    live in `nix/pricer/catalogue.mjs`, which takes a `query` function and
#    does not know which API produced it. Everything there is `async` and
#    awaits that function, so the blocking API's bare rows and the async API's
#    promises both go through one copy of the SQL.
# 3. **Parquet is an extension, and it is not in the engine.** At this version
#    `read_parquet` autoloads `parquet.duckdb_extension.wasm` from
#    extensions.duckdb.org on first use -- 3.0 MB fetched at runtime, from a
#    third party, in a repository whose whole point is that its inputs are
#    pinned. Worse for the verification flow: the fermenter's VM has no egress
#    of its own, so the first query there would fail with an extension error
#    rather than a network one.
#
#    So the extension is pinned too, and laid out as a HOME-shaped tree that
#    DuckDB searches before it reaches for the network:
#    `.duckdb/extensions/extensions.duckdb.org/v<duckdb>/wasm_eh/`. The runner
#    exports HOME to it, turns autoinstall and autoload **off**, and says
#    `LOAD parquet` -- so a missing extension is an error at the second
#    statement instead of a silent download. A read-only store path works;
#    DuckDB only reads from there.
#
#    A browser has no HOME to search, so the page gets the same file a
#    different way: `extensionRepository` is a repository-shaped tree the
#    page's own static host serves, and the page says
#    `SET custom_extension_repository` and then `INSTALL parquet` explicitly,
#    with autoinstall and autoload off exactly as under node. The bytes are
#    the same pinned `fetchurl`; only who hands them over changes.
{ pkgs, lib }:
let
  version = "1.32.0";

  # The DuckDB release this duckdb-wasm is built from, which is the version in
  # the extension repository's path. Read it off the engine rather than
  # guessing: `SELECT version()`, or let the autoload error print the URL it
  # wanted, which is how this one was found.
  duckdbVersion = "1.4.3";

  # `fetchzip` unpacks the tarball and strips `package/`, so each of these is a
  # package root with its own package.json -- which is what node resolution and
  # esbuild both want to see.
  duckdbWasm = pkgs.fetchzip {
    url = "https://registry.npmjs.org/@duckdb/duckdb-wasm/-/duckdb-wasm-${version}.tgz";
    hash = "sha256-45c6jtjYtHNohgZStiQ8hwUfMgIy97LAiBXFLsdVD5A=";
  };

  # The version duckdb-wasm 1.32.0 asks for (`apache-arrow: ^17.0.0`). Taking
  # the range's floor rather than its latest, so the pin does not move.
  arrow = pkgs.fetchzip {
    url = "https://registry.npmjs.org/apache-arrow/-/apache-arrow-17.0.0.tgz";
    hash = "sha256-60IF9H5/UDeEmq0OnFiOJAURaiffx0fF11LNjGFBRbU=";
  };

  flatbuffers = pkgs.fetchzip {
    url = "https://registry.npmjs.org/flatbuffers/-/flatbuffers-24.3.25.tgz";
    hash = "sha256-xyiLMofskcGfAOkR/S1GR69mFDgDuevGwLxOEcJPm3g=";
  };

  # Arrow's compiled output calls into tslib's helpers.
  tslib = pkgs.fetchzip {
    url = "https://registry.npmjs.org/tslib/-/tslib-2.6.3.tgz";
    hash = "sha256-+lw1pjpROeU6nAFqeMPb8Tmhs/41QzUGu1Im4rqnEHA=";
  };

  jsonBignum = pkgs.fetchzip {
    url = "https://registry.npmjs.org/json-bignum/-/json-bignum-0.0.3.tgz";
    hash = "sha256-EUlVi/p4tFxoLXIKC+nlBLgHA4d/PB9YWa8PCEbV6pM=";
  };

  # Parquet reading and writing. 3.0 MB, pinned, and the reason the runner
  # never asks the network for it.
  parquetExtension = pkgs.fetchurl {
    url = "https://extensions.duckdb.org/v${duckdbVersion}/wasm_eh/parquet.duckdb_extension.wasm";
    hash = "sha256-InZcj33HQc2itXGmase7NVKV19aabDflMVsmVnKYT1U=";
  };

  # A HOME for the engine: the one directory layout DuckDB looks in before it
  # tries to install anything.
  home = pkgs.runCommand "duckdb-wasm-home-${version}" { } ''
    dir=$out/.duckdb/extensions/extensions.duckdb.org/v${duckdbVersion}/wasm_eh
    mkdir -p "$dir"
    cp ${parquetExtension} "$dir/parquet.duckdb_extension.wasm"
  '';

  # What esbuild resolves against. A directory of symlinks rather than a copy,
  # because the packages are store paths already.
  modules = pkgs.runCommand "duckdb-wasm-node-modules" { } ''
    mkdir -p $out/@duckdb
    ln -s ${duckdbWasm} $out/@duckdb/duckdb-wasm
    ln -s ${arrow} $out/apache-arrow
    ln -s ${flatbuffers} $out/flatbuffers
    ln -s ${jsonBignum} $out/json-bignum
    ln -s ${tslib} $out/tslib
  '';

  # One bundle, offline. `--packages=bundle` is the default and is stated
  # anyway: the point of this derivation is that nothing is resolved at runtime.
  node = pkgs.runCommand "duckdb-wasm-node-${version}"
    {
      nativeBuildInputs = [ pkgs.esbuild ];
    } ''
    mkdir -p $out
    export NODE_PATH=${modules}

    # The blocking API. No worker, which is why this target is the one node
    # uses.
    #
    # Bundled as CommonJS rather than converted to ESM, and that is not a
    # preference: duckdb's node build and Arrow's node adapters are CommonJS,
    # and esbuild's ESM output turns their `require("node:stream")` into a
    # dynamic require that node refuses at load time. A `.cjs` that an ESM
    # runner imports for its default export keeps every `require` real.
    esbuild ${duckdbWasm}/dist/duckdb-node-blocking.cjs \
      --bundle --platform=node --format=cjs --packages=bundle \
      --outfile=$out/duckdb.cjs \
      --log-level=warning

    # The engine itself. `eh` is the exception-handling build, which is what
    # node and every current browser can run; `mvp` is the fallback for
    # browsers without it and `coi` needs cross-origin isolation headers a
    # static host may not send.
    cp ${duckdbWasm}/dist/duckdb-eh.wasm $out/duckdb.wasm

    cp ${duckdbWasm}/LICENSE $out/LICENSE.duckdb-wasm || true
    echo "${version}" > $out/version
    echo "${duckdbVersion}" > $out/duckdb-version
  '';

  # The same engine, laid out for a static host: three files a page fetches by
  # URL, no bundler on the page's side, nothing resolved at runtime.
  browser = pkgs.runCommand "duckdb-wasm-browser-${version}"
    {
      nativeBuildInputs = [ pkgs.esbuild ];
    } ''
    mkdir -p $out
    export NODE_PATH=${modules}

    # The async API, as ESM because that is what a module script imports. Only
    # Arrow and its three dependencies are bundled in; the engine itself stays
    # a separate .wasm the page fetches, and the worker stays a separate file
    # because `new Worker(url)` needs a URL.
    esbuild ${duckdbWasm}/dist/duckdb-browser.mjs \
      --bundle --platform=browser --format=esm --packages=bundle \
      --outfile=$out/duckdb.mjs \
      --log-level=warning

    # Already a self-contained IIFE in the published package -- no imports to
    # resolve -- so it is copied rather than rebundled. A classic worker, which
    # is what duckdb-wasm's `selectBundle` expects and what works without
    # cross-origin isolation.
    cp ${duckdbWasm}/dist/duckdb-browser-eh.worker.js $out/duckdb-worker.js

    # `eh` for the same reason as the node target: current browsers have
    # exception handling, `mvp` is the fallback nothing here needs, and `coi`
    # wants COOP/COEP headers a static host may not send.
    cp ${duckdbWasm}/dist/duckdb-eh.wasm $out/duckdb.wasm

    cp ${duckdbWasm}/LICENSE $out/LICENSE.duckdb-wasm || true
    echo "${version}" > $out/version
    echo "${duckdbVersion}" > $out/duckdb-version
    du -sh $out | cut -f1 > $out/.total-size
  '';

  # An extension repository, shaped the way DuckDB asks for one, for a static
  # host to serve: `<repository>/v<duckdb>/wasm_eh/<name>.duckdb_extension.wasm`
  # is the path the autoload error named when it tried extensions.duckdb.org,
  # and the path `INSTALL` asks a custom repository for.
  extensionRepository = pkgs.runCommand "duckdb-wasm-extensions-${duckdbVersion}" { } ''
    dir=$out/v${duckdbVersion}/wasm_eh
    mkdir -p "$dir"
    cp ${parquetExtension} "$dir/parquet.duckdb_extension.wasm"
  '';
in
{
  inherit version duckdbVersion node browser home extensionRepository;
  # The extension on its own, for anything that wants to lay it out itself.
  extensions = { parquet = parquetExtension; };
  # The unbundled packages, for a browser target to bundle differently.
  sources = { inherit duckdbWasm arrow flatbuffers jsonBignum tslib modules; };
}
