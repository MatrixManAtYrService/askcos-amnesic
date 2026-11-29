# The page: everything the candidate needs, laid out for a static host.
#
# This exists to test the project's premise rather than any one module. Up to
# now everything ran under node; a tab is a different place, with a different
# inference backend (ONNX Runtime Web rather than onnxruntime-python), real
# download sizes and a memory ceiling.
{ pkgs, lib, chem, modulesWasm, weights }:
let
  model = weights.templateRelevance.bkms_metabolic;

  # ONNX Runtime Web is not in nixpkgs, so take the published package, pinned.
  # 1.24.3 is the closest release to the onnxruntime the harness compares
  # against (python 1.24.4); the web package has no 1.24.4.
  ortVersion = "1.24.3";
  ort = pkgs.fetchzip {
    url = "https://registry.npmjs.org/onnxruntime-web/-/onnxruntime-web-${ortVersion}.tgz";
    hash = "sha256-rDv6xEn83YRcUgGHs/MiihUFlqvk/WWIbozUJnxYDiU=";
  };

  page = pkgs.runCommand "askcos-browser-page" { } ''
    mkdir -p $out/chem $out/module $out/model $out/ort

    cp ${./index.html} $out/index.html
    cp ${./app.mjs} $out/app.mjs
    cp ${./pipeline.mjs} $out/pipeline.mjs
    cp ${../../corpus/template_relevance.txt} $out/corpus.txt

    cp ${chem}/chem.mjs ${chem}/chem.wasm $out/chem/
    cp -r ${modulesWasm}/template_relevance $out/module/
    cp ${model.onnx}/model.onnx ${model.onnx}/meta.json \
       ${model.onnx}/templates.jsonl $out/model/

    # Only the backend the page asks for: the asyncify, jsep and jspi builds
    # are 16 to 26 MB each and nothing here uses them.
    cp ${ort}/dist/ort.wasm.min.mjs $out/ort/
    cp ${ort}/dist/ort-wasm-simd-threaded.mjs \
       ${ort}/dist/ort-wasm-simd-threaded.wasm $out/ort/

    chmod -R u+w $out
    # What a visitor would actually download, before compression.
    du -sh $out | cut -f1 > $out/.total-size
    echo "page: $(cat $out/.total-size)"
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
      exec node ${./serve.mjs} ${page} "''${1:-8099}" "''${2:-browser-digest.json}"
    '';
  };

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
  packages = {
    browser-page = page;
    browser-serve = serve;
    digest-templ-rel = digest;
    diff-digest = diffDigest;
  } // lib.optionalAttrs runsBrowser { browser-headless = headless; };
  apps = {
    browser-page = serve;
    digest-templ-rel = digest;
    diff-digest = diffDigest;
  } // lib.optionalAttrs runsBrowser { browser-headless = headless; };
}
