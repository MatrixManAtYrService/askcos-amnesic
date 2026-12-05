# The ported tree search, runnable over a recording.
#
# Like `nix/expand_one`: no chemistry module, no weights, no inference
# backend. The search is orchestration over a one-step model, a pricer and a
# historian, and the comparison replays what upstream's own callees answered
# rather than calling them again — so everything this needs is in the request
# file. See `modules/mcts/src/recorded.rs` for why.
{ pkgs, lib, modulesWasm }:
let
  runner = pkgs.runCommand "mcts-runner" { } ''
    mkdir -p $out
    cp ${./run.mjs} $out/run.mjs
    cp ${./fixture.mjs} $out/fixture.mjs
  '';

  run = pkgs.writeShellScriptBin "mcts-run" ''
    # usage: mcts-run <searches.jsonl> <answers.jsonl>
    if [ $# -lt 2 ]; then
      echo "usage: mcts-run <searches.jsonl> <answers.jsonl>" >&2
      exit 2
    fi
    exec ${lib.getExe pkgs.nodejs} ${runner}/run.mjs ${modulesWasm} "$1" "$2"
  '';

  # The fixture recording, the real runner over it, and the answers the search
  # owes. Seconds, and it covers what the crate's own tests cannot: the wasm
  # bridge, the runner's line handling, and the recording format that
  # `nix/golden/record_mcts.py` writes from inside upstream's process — the one
  # place where two languages have to agree on a shape by hand.
  check = pkgs.runCommand "mcts-smoke"
    {
      nativeBuildInputs = [ pkgs.nodejs ];
    } ''
    node ${./check.mjs} ${modulesWasm} ${runner} | tee $out
  '';
in
{
  inherit run check runner;
}
