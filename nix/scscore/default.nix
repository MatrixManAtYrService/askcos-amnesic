# The ported scscore, runnable: chemistry, the wasm module and the weights,
# with a node entry point.
#
# Separate from nix/browser because scscore needs no inference backend — there
# is no ONNX — so this is a third of the page's size and runs under node in
# seconds. When the page grows a complexity column it will take these same
# three inputs.
{ pkgs, lib, chem, modulesWasm, weights }:
let
  model = weights.scscore.weights;

  runner = pkgs.runCommand "scscore-runner" { } ''
    mkdir -p $out
    cp ${./run.mjs} $out/run.mjs
  '';
in
pkgs.writeShellScriptBin "scscore-run" ''
  # usage: scscore-run <corpus> <out.json>
  exec ${lib.getExe pkgs.nodejs} ${runner}/run.mjs \
    ${chem} ${modulesWasm} ${model} "$1" "$2"
''
