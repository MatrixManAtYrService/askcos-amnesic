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
    cp ${./fixture.mjs} $out/fixture.mjs
  '';

  run = pkgs.writeShellScriptBin "expand-one-run" ''
    # usage: expand-one-run <requests.jsonl> <answers.jsonl>
    if [ $# -lt 2 ]; then
      echo "usage: expand-one-run <requests.jsonl> <answers.jsonl>" >&2
      exit 2
    fi
    exec ${lib.getExe pkgs.nodejs} ${runner}/run.mjs ${modulesWasm} "$1" "$2"
  '';

  # The fixture recording, the real runner over it, and the answers the rules
  # require. Cheap, and it covers what the crate's own tests cannot: the wasm
  # bridge, the runner's line handling, and the recording format that
  # `nix/golden/record_expand_one.py` writes from inside upstream's process —
  # the one place where two languages have to agree on a shape by hand.
  check = pkgs.runCommand "expand-one-smoke"
    {
      nativeBuildInputs = [ pkgs.nodejs ];
    } ''
    node ${./check.mjs} ${modulesWasm} ${runner} | tee $out
  '';
in
{
  inherit run check runner;
}
