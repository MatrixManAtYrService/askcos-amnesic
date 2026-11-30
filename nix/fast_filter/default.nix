# The ported fast_filter, runnable: chemistry, the wasm module and the weights,
# with a node entry point.
#
# The same shape as nix/scscore — no inference backend, because there is no
# ONNX here either. When the page grows a filter step it will take these same
# three inputs.
{ pkgs, lib, chem, modulesWasm, weights }:
let
  model = weights.fastFilter.weights;

  runner = pkgs.runCommand "fast-filter-runner" { } ''
    mkdir -p $out
    cp ${./run.mjs} $out/run.mjs
  '';
in
pkgs.writeShellScriptBin "fast-filter-run" ''
  # usage: fast-filter-run <corpus> <out.json> [threshold]
  exec ${lib.getExe pkgs.nodejs} ${runner}/run.mjs \
    ${chem} ${modulesWasm} ${model} "$1" "$2" ''${3:-}
''
