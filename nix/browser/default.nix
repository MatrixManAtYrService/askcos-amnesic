# The page: everything the candidate needs, laid out for a static host.
#
# This exists to test the project's premise rather than any one module. Up to
# now everything ran under node; a tab is a different place, with a different
# inference backend (ONNX Runtime Web rather than onnxruntime-python), real
# download sizes and a memory ceiling.
{ pkgs, lib, chem, modulesWasm, weights, duckdb, ort, pricerFiles, pricerFixture
  # `nix/data`: the manifest and chunks the runtime reads its data through.
, data }:
let
  # The set the first page (`app.mjs`) and the digest are about.
  model = weights.templateRelevance.bkms_metabolic;
  # Every set the host holds, a directory each under `model/`. The runtime
  # fetches one when a question first names it, so a visitor who never asks
  # for the larger pays nothing for it.
  models = { inherit (weights.templateRelevance) bkms_metabolic pistachio reaxys; };
  # What the runtime reads: every set, as a manifest and hash-named chunks.
  # `model/`, `filter/`, `scorer/` and the catalogue are here as plain files
  # too, for the two earlier pages (`app.mjs`, `pricer.mjs`), which fetch
  # them by path.
  # BKMS's precedent counts with them, as the node runtime holds
  # (`nix/live`): a search stores them on every chemical.
  pageData = data.of { sets = lib.attrNames models; precedents = [ "precedents_bkms" ]; modules = data.allModules; };
  layCatalogue = data.layCatalogue { manifest = "${pageData}/manifest.json"; };

  # Pinned in `nix/ort`, which the live node runner shares.

  page = pkgs.runCommand "askcos-browser-page" { } ''
    mkdir -p $out/chem $out/module $out/model $out/ort $out/duckdb

    cp ${./index.html} $out/index.html
    cp ${./app.mjs} $out/app.mjs
    cp ${./pipeline.mjs} $out/pipeline.mjs
    cp ${../../corpus/template_relevance.txt} $out/corpus.txt

    # The pricer is a second page rather than a second panel on the first.
    # Not for tidiness: the retro page spends tens of seconds loading a 157 MB
    # ONNX graph before it is ready, and a visitor -- or a driver -- who only
    # wants to know what a molecule costs should not pay for that. The two
    # share the host, the server, the driver and `catalogue.mjs`; they share no
    # boot.
    cp ${./pricer.html} $out/pricer.html
    cp ${./pricer.mjs} $out/pricer.mjs
    cp ${pricerFiles}/catalogue.mjs $out/catalogue.mjs

    # The engine, its worker and the parquet extension, all from this origin:
    # see `nix/duckdb` for why the extension is here rather than fetched.
    cp ${duckdb.browser}/duckdb.mjs ${duckdb.browser}/duckdb-worker.js \
       ${duckdb.browser}/duckdb.wasm $out/duckdb/
    cp -r ${duckdb.extensionRepository} $out/duckdb-extensions

    # A catalogue to answer from when nothing is laid over it. The real one is
    # 739,719 rows built from Mongo by the verification flow and handed to the
    # server as an overlay; this is six rows and five molecules, so that
    # opening the page is enough to see it work.
    cp ${pricerFixture}/catalogue.parquet $out/catalogue.parquet
    cp ${pricerFixture}/corpus.txt $out/pricer-corpus.txt

    cp ${chem}/chem.mjs ${chem}/chem.wasm $out/chem/
    cp -r ${modulesWasm}/template_relevance $out/module/
    cp -r ${modulesWasm}/pricer $out/module/
    ${lib.concatStrings (lib.mapAttrsToList (name: set: ''
      mkdir $out/model/${name}
      ln -s ${set.onnx}/model.onnx ${set.onnx}/meta.json \
            ${set.onnx}/templates.jsonl $out/model/${name}/
    '') models)}
    ln -s ${pageData}/manifest.json $out/manifest.json
    mkdir $out/data
    mirror() {
      ${data.mirror pageData}
    }
    mirror $out/data

    # Only the backend the page asks for: the asyncify, jsep and jspi builds
    # are 16 to 26 MB each and nothing here uses them.
    cp ${ort}/dist/ort.wasm.min.mjs $out/ort/
    cp ${ort}/dist/ort-wasm-simd-threaded.mjs \
       ${ort}/dist/ort-wasm-simd-threaded.wasm $out/ort/

    # The runtime page: every ported piece, the page's half of the runtime and
    # the worker's, laid out as `web/runtime/worker.mjs` fetches them. The
    # sources keep their place in the repository, as they do under node,
    # because they import each other by relative path.
    cp ${./runtime.html} $out/runtime.html
    cp ${./runtime.mjs} $out/runtime.mjs
    cp ${./runtime-cases.jsonl} $out/runtime-cases.jsonl
    cp -r ${../../web} $out/web
    cp -r ${../../amnesic} $out/amnesic
    mkdir -p $out/planner-chem $out/filter $out/scorer $out/pricer
    cp ${chem.planner}/chem.mjs ${chem.planner}/chem.wasm $out/planner-chem/
    mkdir -p $out/gateway-chem
    cp ${chem.gateway}/chem.mjs ${chem.gateway}/chem.wasm $out/gateway-chem/
    # The forward predictor's own chemistry: see `nix/chem/forward.cpp`.
    mkdir -p $out/forward-chem
    cp ${chem.forward}/chem.mjs ${chem.forward}/chem.wasm $out/forward-chem/
    # The atom mapper's own chemistry: see `nix/chem/mapper.cpp`.
    mkdir -p $out/mapper-chem
    cp ${chem.mapper}/chem.mjs ${chem.mapper}/chem.wasm $out/mapper-chem/
    for module in expand_one fast_filter scscore mcts retro_star context_recommender forward_wldn5 atom_map_rxnmapper; do
      cp -r ${modulesWasm}/$module $out/module/
    done
    cp ${weights.fastFilter.weights}/meta.json ${weights.fastFilter.weights}/weights.bin $out/filter/
    cp ${weights.scscore.weights}/meta.json ${weights.scscore.weights}/weights.bin $out/scorer/
    cp ${pricerFiles}/catalogue.mjs $out/pricer/catalogue.mjs

    chmod -R u+w $out
    du -Lshc $out/chem $out/planner-chem $out/gateway-chem $out/module $out/model $out/filter $out/scorer \
            $out/ort $out/duckdb $out/duckdb-extensions $out/catalogue.parquet \
            $out/web $out/amnesic | tail -1 | cut -f1 > $out/.runtime-size
    for part in chem planner-chem gateway-chem forward-chem mapper-chem module model filter scorer ort duckdb duckdb-extensions; do
      echo "$part $(du -Lsk $out/$part | cut -f1)"
    done > $out/.runtime-parts
    # Everything the host serves, before compression. Not what one visitor
    # downloads: the two pages share no assets, so the retro page costs the
    # model and ORT and the pricer page costs the engine, the extension and the
    # catalogue. Both are written down, because "does this fit in a tab" is a
    # question each page answers for itself.
    du -Lsh $out | cut -f1 > $out/.total-size
    du -shc $out/duckdb $out/duckdb-extensions $out/catalogue.parquet \
            $out/module/pricer | tail -1 | cut -f1 > $out/.pricer-size
    echo "page: $(cat $out/.total-size) in all, pricer $(cat $out/.pricer-size)"
  '';

  # digest.mjs imports pipeline.mjs beside it, so they have to share a
  # directory rather than be two store paths.
  scripts = pkgs.runCommand "askcos-browser-scripts" { } ''
    mkdir -p $out
    cp ${./digest.mjs} $out/digest.mjs
    cp ${./pipeline.mjs} $out/pipeline.mjs
  '';

  # headless.mjs spawns serve.mjs from beside itself, for the same reason.
  driver = pkgs.runCommand "askcos-browser-driver" { } ''
    mkdir -p $out
    cp ${./headless.mjs} $out/headless.mjs
    cp ${./serve.mjs} $out/serve.mjs
  '';

  # The candidate's answers without a person clicking anything: a real
  # browser, the page as a visitor gets it, the digest written out. chromium
  # is Linux-only in nixpkgs, which is one more reason this arm belongs on the
  # fermenter rather than on the Mac.
  headless = pkgs.writeShellApplication {
    name = "browser-headless";
    runtimeInputs = [ pkgs.nodejs ];
    text = ''
      exec node ${driver}/headless.mjs ${lib.getExe pkgs.chromium} ${page} \
        "''${1:--}" "''${2:-8099}"
    '';
  };

  serve = pkgs.writeShellApplication {
    name = "browser-page";
    runtimeInputs = [ pkgs.nodejs ];
    text = ''
      echo "page size: $(cat ${page}/.total-size)" >&2
      exec node ${./serve.mjs} ${page} "''${1:-8099}" "''${2:-browser-digest.json}" "''${@:3}"
    '';
  };

  # The pricer's answers from a tab, over a catalogue a run decides. Same page,
  # same server and same driver as the retro arm; what differs is which page is
  # opened, which flag says it is ready and which function is called.
  headlessPricer = pkgs.writeShellApplication {
    name = "browser-pricer";
    runtimeInputs = [ pkgs.nodejs ];
    text = ''
      if [ $# -lt 1 ]; then
        echo "usage: browser-pricer <answers.json> [catalogue.parquet] [corpus.txt] [port]" >&2
        echo "       with no catalogue or corpus, the page's own fixture answers" >&2
        exit 2
      fi
      overlay=()
      if [ -n "''${2:-}" ]; then overlay+=(--overlay "catalogue.parquet=$2"); fi
      if [ -n "''${3:-}" ]; then overlay+=(--overlay "pricer-corpus.txt=$3"); fi
      echo "pricer page: $(cat ${page}/.pricer-size)" >&2
      exec node ${driver}/headless.mjs ${lib.getExe pkgs.chromium} ${page} \
        "$1" "''${4:-8098}" \
        --path /pricer.html --ready __pricerReady --call __runPricer "''${overlay[@]}"
    '';
  };

  # A search in a tab, through the dispatcher and the queue, and the state
  # file it leaves. `<answers.json>.state.json` is written beside the answers,
  # for `state-replay` to hold to the same digest.
  headlessRuntime = pkgs.writeShellApplication {
    name = "browser-runtime";
    runtimeInputs = [ pkgs.nodejs ];
    text = ''
      if [ $# -lt 1 ]; then
        echo "usage: browser-runtime <answers.json> [catalogue.parquet] [cases.jsonl] [port] [minutes]" >&2
        echo "       with no catalogue or cases, the page's own fixtures answer" >&2
        exit 2
      fi
      ${layCatalogue}
      overlay=()
      if [ -n "''${2:-}" ]; then lay_catalogue "$2" --overlay; fi
      if [ -n "''${3:-}" ]; then overlay+=(--overlay "runtime-cases.jsonl=$3"); fi
      echo "runtime page: $(cat ${page}/.runtime-size)" >&2
      exec node ${driver}/headless.mjs ${lib.getExe pkgs.chromium} ${page} \
        "$1" "''${4:-8097}" \
        --path /runtime.html --ready __runtimeReady --call __runSearches \
        --run-minutes "''${5:-600}" "''${overlay[@]}"
    '';
  };

  # Deliberately not a `nix` check. A build sandbox would have to run chromium
  # with its own sandbox disabled and a writable HOME, and a check that needs
  # those is a worse witness to "a browser and a static host are enough" than
  # the same run on the fermenter, where the page is served and driven exactly
  # as the comparison drives it. The fixture is what makes the latter cheap:
  # `browser-pricer answers.json` with no catalogue answers five molecules in
  # seconds and needs nothing from Mongo.

  # The same candidate under node, digested the same way, so the two can be
  # compared. The only difference is where the logits come from.
  digest = pkgs.writeShellApplication {
    name = "digest-templ-rel";
    runtimeInputs = [ pkgs.nodejs ];
    text = ''
      if [ $# -lt 1 ]; then
        echo "usage: digest-templ-rel <logits.json> [out.json]" >&2
        exit 2
      fi
      exec node ${scripts}/digest.mjs ${chem} ${modulesWasm} ${model.onnx} \
        ${../../corpus/template_relevance.txt} "$1" "''${2:--}"
    '';
  };

  diffDigest = pkgs.writeShellApplication {
    name = "diff-digest";
    runtimeInputs = [ pkgs.python3 ];
    text = ''
      if [ $# -lt 2 ]; then
        echo "usage: diff-digest <a.json> <b.json>" >&2
        exit 2
      fi
      exec python3 ${./diff_digest.py} "$1" "$2"
    '';
  };
  # chromium is not packaged for darwin in nixpkgs.
  runsBrowser = pkgs.stdenv.hostPlatform.isLinux;
in
{
  inherit page driver runsBrowser;
  packages = {
    browser-page = page;
    browser-serve = serve;
    digest-templ-rel = digest;
    diff-digest = diffDigest;
  } // lib.optionalAttrs runsBrowser {
    browser-headless = headless;
    browser-pricer = headlessPricer;
    browser-runtime = headlessRuntime;
  };
  apps = {
    browser-page = serve;
    digest-templ-rel = digest;
    diff-digest = diffDigest;
  } // lib.optionalAttrs runsBrowser {
    browser-headless = headless;
    browser-pricer = headlessPricer;
    browser-runtime = headlessRuntime;
  };
}
