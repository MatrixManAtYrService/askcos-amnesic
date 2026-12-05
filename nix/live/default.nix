# The port, live: every ported piece composed, with nothing recorded.
#
# Until this, each component ran alone against a recording of the others. Here
# `expand_one` is driven by the tab's own services — the chemistry module, the
# template model under ONNX Runtime Web, the filter, the scorer, the Parquet
# catalogue through DuckDB-WASM — by the loop in `amnesic/replay.mjs`. Under
# node, because nothing in it needs a DOM; the page loads the same files into a
# worker. PLAN.md phase 6, stage 1.
{ pkgs, lib, chem, modulesWasm, weights, duckdb, ort, pricerFiles, pricerFixture }:
let
  model = weights.templateRelevance.bkms_metabolic;

  # The sources keep the layout they have in the repository, because
  # `web/runtime/expand.mjs` imports `amnesic/replay.mjs` by relative path and
  # will do the same when a bundler reads it.
  runner = pkgs.runCommand "live-runner" { } ''
    mkdir -p $out/web/runtime $out/amnesic $out/nix/live
    cp ${../../web/runtime/expand.mjs} $out/web/runtime/expand.mjs
    cp ${../../web/runtime/search.mjs} $out/web/runtime/search.mjs
    cp ${../../amnesic/replay.mjs} $out/amnesic/replay.mjs
    cp ${./load.mjs} $out/nix/live/load.mjs
    cp ${./expand.mjs} $out/nix/live/expand.mjs
    cp ${./search.mjs} $out/nix/live/search.mjs
    cp ${./world.mjs} $out/nix/live/world.mjs
    cp ${./check.mjs} $out/nix/live/check.mjs
  '';

  dirs = pkgs.writeText "live-dirs.json" (builtins.toJSON {
    chemDir = "${chem}";
    # The planners' RDKit, which is not the models': see `nix/chem`.
    plannerChemDir = "${chem.planner}";
    moduleDir = "${modulesWasm}";
    modelDir = "${model.onnx}";
    filterDir = "${weights.fastFilter.weights}";
    scorerDir = "${weights.scscore.weights}";
    duckdbDir = "${duckdb.node}";
    ortDir = "${ort}";
    pricerDir = "${pricerFiles}";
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
in
{
  inherit expand search world check runner;
}
