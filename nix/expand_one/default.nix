# The ported expand_one, runnable over a recording.
#
# The thinnest of the three runners: no chemistry module, no weights, no
# inference backend. `expand_one` is orchestration, and the comparison replays
# what upstream's own services answered rather than calling them again — so
# everything this needs is in the request file. See
# `modules/expand_one/src/recorded.rs` for why.
{ pkgs, lib, modulesWasm }:
let
  runner = pkgs.runCommand "expand-one-runner" { } ''
    mkdir -p $out
    cp ${./run.mjs} $out/run.mjs
  '';
in
pkgs.writeShellScriptBin "expand-one-run" ''
  # usage: expand-one-run <requests.jsonl> <answers.jsonl>
  if [ $# -lt 2 ]; then
    echo "usage: expand-one-run <requests.jsonl> <answers.jsonl>" >&2
    exit 2
  fi
  exec ${lib.getExe pkgs.nodejs} ${runner}/run.mjs ${modulesWasm} "$1" "$2"
''
