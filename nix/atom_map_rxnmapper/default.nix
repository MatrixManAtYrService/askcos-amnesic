# The ported atom mapper, runnable: its own chemistry, the wasm module, the
# converted graph and ONNX Runtime Web, with a node entry point. The shape of
# nix/forward_wldn5, and for the same reason.
{ pkgs, lib, chem, modulesWasm, weights, ort }:
let
  model = weights.atomMapRxnmapper.weights;

  # `run.mjs` answers through `web/runtime/mapper.mjs`, which imports
  # `amnesic/` by relative path, so the sources keep their places.
  runner = pkgs.runCommand "atom-map-rxnmapper-runner" { } ''
    mkdir -p $out/nix/atom_map_rxnmapper
    cp -r ${../../web} $out/web
    cp -r ${../../amnesic} $out/amnesic
    cp ${./run.mjs} $out/nix/atom_map_rxnmapper/run.mjs
  '';

  # `mapperChem` is the chemistry to run with: the page's by default.
  runWith = name: mapperChem: pkgs.writeShellScriptBin name ''
    # usage: ${name} <corpus> <out.json> [recording.json]
    exec ${lib.getExe pkgs.nodejs} ${runner}/nix/atom_map_rxnmapper/run.mjs \
      ${runner} ${mapperChem} ${modulesWasm} ${model} ${ort} "$1" "$2" ''${3:-}
  '';
  run = runWith "atom-map-rxnmapper-run" chem.mapper;
  # At the release upstream's service pins (`conda install rdkit=2020.09.5`).
  runPinned = runWith "atom-map-rxnmapper-run-pinned" chem.mapperVariants."2020.09.5";

  # What a build can know. The committed recording is what upstream's own
  # interpreters made of the corpus: the mapper's environment for the
  # mapping, `expand_one`'s for the reacting atoms. The page's whole port --
  # chemistry, tokenizer, the graph under ONNX Runtime Web, the mapping --
  # is held to it line by line: the same input to the network, the same
  # mapping, the same mapped reaction, and the same reacting atoms, with
  # the confidence inside the conversion's own rounding. A line that
  # differs fails the build, because none does. One line's renumbered
  # reactants are the same molecule with the same atoms numbered the same,
  # written in another order: `expand_one` writes them with RDKit 2022.09.5
  # and this build with the mapper's release. Read and written again by one
  # RDKit the two are one string; that is counted, and held to one.
  check = pkgs.runCommand "atom-map-rxnmapper-smoke" { nativeBuildInputs = [ pkgs.nodejs pkgs.jq ]; } ''
    ${lib.getExe run} ${../../corpus/fast_filter.txt} answers.json ${../../golden/atom_map_rxnmapper.json} | tee $out
    jq -e '.compared.cases >= 280 and .compared.answered_both >= 280 and .compared.one_failed == 0' answers.json
    jq -e '.compared.reaction_differs == 0 and .compared.ids_differ == 0' answers.json
    jq -e '.compared.vector_differs == 0 and .compared.mapped_rxn_differs == 0' answers.json
    jq -e '.compared.reacting_atoms_differ == 0 and .compared.mapped_smiles_differ == 0 and .compared.raised_one_side == 0' answers.json
    jq -e '.compared.mapped_smiles_respelled <= 1' answers.json
    jq -e '.compared.worst_atom_confidence < 1e-3' answers.json
  '';
in
run // { inherit check runner runPinned; }
