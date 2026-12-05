# The ported Retro* planner, runnable over a recording.
#
# Like `nix/mcts`: no chemistry module, no weights, no inference backend. The
# planner is orchestration over a one-step model, a pricer, a historian and a
# value function, and the comparison replays what upstream's own callees
# answered rather than calling them again — so everything this needs is in the
# request file. See `modules/retro_star/src/recorded.rs` for why.
{ pkgs, lib, modulesWasm }:
let
  runner = pkgs.runCommand "retro-star-runner" { } ''
    mkdir -p $out
    cp ${./run.mjs} $out/run.mjs
    cp ${./fixture.mjs} $out/fixture.mjs
  '';

  run = pkgs.writeShellScriptBin "retro-star-run" ''
    # usage: retro-star-run <searches.jsonl> <answers.jsonl>
    if [ $# -lt 2 ]; then
      echo "usage: retro-star-run <searches.jsonl> <answers.jsonl>" >&2
      exit 2
    fi
    exec ${lib.getExe pkgs.nodejs} ${runner}/run.mjs ${modulesWasm} "$1" "$2"
  '';

  # The fixture recording, the real runner over it, and the answers the
  # planner owes. Seconds, and it covers what the crate's own tests cannot:
  # the wasm bridge, the runner's line handling, and the recording format that
  # `askcos_verify.searches` assembles on the comparison's side — the one place
  # where two languages have to agree on a shape by hand.
  check = pkgs.runCommand "retro-star-smoke"
    {
      nativeBuildInputs = [ pkgs.nodejs ];
    } ''
    node ${./check.mjs} ${modulesWasm} ${runner} | tee $out
  '';
in
{
  inherit run check runner;
}
