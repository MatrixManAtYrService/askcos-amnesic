# The ported condition recommender, runnable: chemistry, the wasm module and
# the weights, with a node entry point. The shape of nix/fast_filter, and
# for the same reason: no inference backend, because the model is ported.
{ pkgs, lib, chem, modulesWasm, weights }:
let
  model = weights.contextRecommender.weights;

  # `run.mjs` answers through `web/runtime/context.mjs`, which imports
  # `amnesic/` by relative path, so the sources keep their places.
  runner = pkgs.runCommand "context-recommender-runner" { } ''
    mkdir -p $out/nix/context_recommender
    cp -r ${../../web} $out/web
    cp -r ${../../amnesic} $out/amnesic
    cp ${./run.mjs} $out/nix/context_recommender/run.mjs
  '';

  run = pkgs.writeShellScriptBin "context-recommender-run" ''
    # usage: context-recommender-run <corpus> <out.json> [n conditions]
    exec ${lib.getExe pkgs.nodejs} ${runner}/nix/context_recommender/run.mjs \
      ${runner} ${chem} ${modulesWasm} ${model} "$1" "$2" ''${3:-}
  '';

  # What a build can know: the module loads its 155 MB under wasm, answers
  # the probes the weights came with, and both routes answer a reaction.
  check = pkgs.runCommand "context-recommender-smoke" { nativeBuildInputs = [ pkgs.nodejs pkgs.jq ]; } ''
    ${lib.getExe run} ${../../corpus/context_recommender.txt} answers.json | tee $out
    jq -e '.probes.compared >= 50 and .probes.choices_differ == 0 and .probes.worst_score < 1e-4' answers.json
    jq -e '[.cases[] | select(.uncleaned.result)] | length >= 10' answers.json
    jq -e '.cases[0].uncleaned.result.conditions | length == 10' answers.json
    jq -e '.cases[0].cleaned.result | length == 10' answers.json
  '';
in
run // { inherit check runner; }
