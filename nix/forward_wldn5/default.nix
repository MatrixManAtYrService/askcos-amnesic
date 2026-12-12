# The ported forward predictor, runnable: its own chemistry, the wasm module
# and the weights, with a node entry point. The shape of
# nix/context_recommender, and for the same reason.
{ pkgs, lib, chem, modulesWasm, weights }:
let
  model = weights.forwardWldn5.weights;

  # `run.mjs` answers through `web/runtime/forward.mjs`, which imports
  # `amnesic/` by relative path, so the sources keep their places.
  runner = pkgs.runCommand "forward-wldn5-runner" { } ''
    mkdir -p $out/nix/forward_wldn5
    cp -r ${../../web} $out/web
    cp -r ${../../amnesic} $out/amnesic
    cp ${./run.mjs} $out/nix/forward_wldn5/run.mjs
  '';

  # `forwardChem` is the chemistry to run with: the page's by default, and
  # the one at the recording's RDKit for the check below.
  runWith = name: forwardChem: pkgs.writeShellScriptBin name ''
    # usage: ${name} <corpus> <out.json> [as-it-was|nothing]
    exec ${lib.getExe pkgs.nodejs} ${runner}/nix/forward_wldn5/run.mjs \
      ${runner} ${forwardChem} ${modulesWasm} ${model} "$1" "$2" ''${3:-}
  '';
  run = runWith "forward-wldn5-run" chem.forward;
  # At the release upstream's service pins (`conda install rdkit=2020.09.5`).
  runPinned = runWith "forward-wldn5-run-pinned" chem.forwardVariants."2020.09.5";
  runRecorded = runWith "forward-wldn5-run-recorded" chem.forwardVariants.${pkgs.python3Packages.rdkit.version};

  # What a build can know. At the RDKit the weights' probes were recorded
  # with, and reading a removed bond as that machine read it, the whole
  # port -- chemistry, networks under wasm, bookkeeping -- gives upstream's
  # own answer for every line, to the rounding of two float32 sums. And the
  # page's own chemistry, at another RDKit, answers the same lines.
  check = pkgs.runCommand "forward-wldn5-smoke" { nativeBuildInputs = [ pkgs.nodejs pkgs.jq ]; } ''
    ${lib.getExe runRecorded} ${../../corpus/forward_wldn5.txt} recorded.json recorded
    jq -e '.probes.compared >= 60 and .probes.answered_both >= 50 and .probes.failed_both >= 5' recorded.json
    jq -e '.probes.one_failed == 0 and .probes.products_differ == 0 and .probes.worst_prob < 1e-3' recorded.json
    ${lib.getExe run} ${../../corpus/forward_wldn5.txt} answers.json | tee $out
    jq -e '[.cases[] | select(.results)] | length >= 50' answers.json
    jq -e '[.cases[] | select(.failed)] | length >= 5' answers.json
    jq -e '.cases[0].results[0][0].outcome.smiles == "CCCCOCCCC"' answers.json
  '';
in
run // { inherit check runner runRecorded runPinned; }
