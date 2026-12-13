# The port, live: every ported piece composed, with nothing recorded.
#
# Until this, each component ran alone against a recording of the others. Here
# `expand_one` is driven by the tab's own services — the chemistry module, the
# template model under ONNX Runtime Web, the filter, the scorer, the Parquet
# catalogue through DuckDB-WASM — by the loop in `amnesic/replay.mjs`. Under
# node, because nothing in it needs a DOM; the page loads the same files into a
# worker. PLAN.md phase 6, stage 1.
{ pkgs, lib, chem, modulesWasm, weights, duckdb, ort, pricerFiles, pricerFixture, precedentFiles }:
let
  # The template sets a runner can be asked for.
  models = { inherit (weights.templateRelevance) bkms_metabolic pistachio reaxys; };

  # The sources keep the layout they have in the repository, because
  # `web/runtime/expand.mjs` imports `amnesic/replay.mjs` by relative path and
  # will do the same when a bundler reads it.
  runner = pkgs.runCommand "live-runner" { } ''
    mkdir -p $out/nix/live
    cp -r ${../../web} $out/web
    cp -r ${../../amnesic} $out/amnesic
    cp ${./load.mjs} $out/nix/live/load.mjs
    cp ${./expand.mjs} $out/nix/live/expand.mjs
    cp ${./search.mjs} $out/nix/live/search.mjs
    cp ${./ask.mjs} $out/nix/live/ask.mjs
    cp ${./world.mjs} $out/nix/live/world.mjs
    cp ${./check.mjs} $out/nix/live/check.mjs
    cp ${./gateway_check.mjs} $out/nix/live/gateway_check.mjs
    cp ${./replay.mjs} $out/nix/live/replay.mjs
  '';

  dirs = pkgs.writeText "live-dirs.json" (builtins.toJSON {
    chemDir = "${chem}";
    # The planners' RDKit, which is not the models': see `nix/chem`.
    plannerChemDir = "${chem.planner}";
    # The gateway's own RDKit calls: see `nix/chem/gateway.cpp`.
    gatewayChemDir = "${chem.gateway}";
    moduleDir = "${modulesWasm}";
    # One directory a template set; a runner is told which by name.
    modelDirs = lib.mapAttrs (_: set: "${set.onnx}") models;
    filterDir = "${weights.fastFilter.weights}";
    scorerDir = "${weights.scscore.weights}";
    # The condition recommender's weights: read when a step first asks it.
    contextDir = "${weights.contextRecommender.weights}";
    # The forward predictor's weights and its own chemistry, likewise.
    forwardDir = "${weights.forwardWldn5.weights}";
    forwardChemDir = "${chem.forward}";
    # The atom mapper's graph and its own chemistry, likewise.
    mapperDir = "${weights.atomMapRxnmapper.weights}";
    mapperChemDir = "${chem.mapper}";
    duckdbDir = "${duckdb.node}";
    ortDir = "${ort}";
    pricerDir = "${pricerFiles}";
    # The precedent counts anybody may use: BKMS's, which is what upstream's
    # stack on the fermenter is seeded with.
    precedents = [ { named = "bkms"; path = "${precedentFiles.precedents_bkms}/bkms.parquet"; } ];
    runtimeDir = "${runner}";
  });

  expand = pkgs.writeShellScriptBin "live-expand-run" ''
    if [ $# -lt 4 ]; then
      echo "usage: live-expand-run <catalogue.parquet> <corpus.txt> <answers.jsonl> <callees.jsonl> [model]" >&2
      exit 2
    fi
    # Where DuckDB finds the pinned parquet extension: see `nix/duckdb`.
    export HOME=${duckdb.home}
    exec ${lib.getExe pkgs.nodejs} ${runner}/nix/live/expand.mjs ${dirs} "$@"
  '';

  search = pkgs.writeShellScriptBin "live-search-run" ''
    if [ $# -lt 3 ]; then
      echo "usage: live-search-run <catalogue.parquet> <cases.jsonl> <out dir> [model]" >&2
      echo "       a case is {id, planner: mcts|retro_star, target, options}" >&2
      exit 2
    fi
    export HOME=${duckdb.home}
    exec ${lib.getExe pkgs.nodejs} ${runner}/nix/live/search.mjs ${dirs} "$@"
  '';

  ask = pkgs.writeShellScriptBin "live-gateway-ask" ''
    if [ $# -lt 3 ]; then
      echo "usage: live-gateway-ask <catalogue.parquet> <steps.jsonl> <out.jsonl> [model]" >&2
      echo "       a step is {name, method, url, body} or {name, standardize: file}" >&2
      exit 2
    fi
    export HOME=${duckdb.home}
    exec ${lib.getExe pkgs.nodejs} ${runner}/nix/live/ask.mjs ${dirs} "$@"
  '';

  world = pkgs.writeShellScriptBin "live-world-run" ''
    if [ $# -lt 3 ]; then
      echo "usage: live-world-run <catalogue.parquet> <asks.json> <out.json> [model]" >&2
      exit 2
    fi
    export HOME=${duckdb.home}
    exec ${lib.getExe pkgs.nodejs} ${runner}/nix/live/world.mjs ${dirs} "$@"
  '';

  # Three molecules over the fixture catalogue. It cannot say the answers are
  # upstream's — that is the fermenter's job — but it can say the things a
  # build can know: every piece loads, the loop reaches a fixed point, and the
  # recording it leaves behind replays to the same bytes with no service
  # present, which is the property the state file and the cache stand on.
  check = pkgs.runCommand "live-expand-smoke"
    {
      nativeBuildInputs = [ pkgs.nodejs ];
    } ''
    export HOME=${duckdb.home}
    node ${runner}/nix/live/check.mjs ${dirs} ${pricerFixture}/catalogue.parquet | tee $out
  '';

  # A saved session, replayed with the ported crates and nothing else.
  replay = pkgs.writeShellScriptBin "state-replay" ''
    if [ $# -lt 1 ]; then
      echo "usage: state-replay <state.json> [out.json] [answers.jsonl]" >&2
      exit 2
    fi
    exec ${lib.getExe pkgs.nodejs} ${runner}/nix/live/replay.mjs ${dirs} "$@"
  '';

  # The page's half under node: the queue, the dispatcher, the state file and
  # the gateway, with the runtime behind a message port as it is in a tab.
  gatewayCheck = pkgs.runCommand "live-gateway-check"
    {
      nativeBuildInputs = [ pkgs.nodejs ];
    } ''
    export HOME=${duckdb.home}
    node ${runner}/nix/live/gateway_check.mjs ${dirs} ${pricerFixture}/catalogue.parquet | tee $out
  '';
in
{
  inherit expand search world ask check runner replay gatewayCheck dirs;
}
