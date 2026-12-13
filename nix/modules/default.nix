# Rust module crates: native tests, and wasm-bindgen builds for the browser.
{ pkgs, lib, scscoreWeights, fastFilterWeights, contextWeights, forwardWeights, mapperWeights }:
let
  src = ../../modules;
  cargoLock.lockFile = ../../modules/Cargo.lock;

  # Native build, so `nix flake check` runs the crates' own tests.
  native = pkgs.rustPlatform.buildRustPackage {
    pname = "askcos-modules";
    version = "0.1.0";
    inherit src cargoLock;
    # So `the_real_weights_load_and_score` runs here rather than being skipped:
    # it compares the port against the scores upstream's own arithmetic gives
    # for 204 fingerprints, which is the only check in the crate that the
    # binary format is read the way it was written.
    SCSCORE_WEIGHTS = scscoreWeights;
    # And `the_real_weights_score_the_probes`, which compares the fast_filter
    # port with TensorFlow's own scores for 291 real reactions' fingerprints.
    FAST_FILTER_WEIGHTS = fastFilterWeights;
    # And `the_real_weights_answer_the_probes`, which holds the condition
    # recommender's port to a transcription of upstream's arithmetic over 60
    # real reactions' fingerprints: every choice the same, in order.
    CONTEXT_RECOMMENDER_WEIGHTS = contextWeights;
    # And `the_real_weights_answer_the_probes` of the forward predictor,
    # which holds its port to what upstream's own Python made of 64 lines of
    # a corpus, on TensorFlow, at every stage between the two halves of the
    # chemistry.
    FORWARD_WLDN5_WEIGHTS = forwardWeights;
    # And `the_probes_tokenize_as_python_does` of the atom mapper, which
    # holds its tokenizer to Python's own regular expression and the
    # vocabulary over 48 real reactions.
    ATOM_MAP_RXNMAPPER_WEIGHTS = mapperWeights;
    # Only the library crates matter here; there is nothing to install.
    postInstall = "mkdir -p $out";
  };

  wasm = pkgs.stdenv.mkDerivation {
    pname = "askcos-modules-wasm";
    version = "0.1.0";
    inherit src;

    cargoDeps = pkgs.rustPlatform.importCargoLock cargoLock;

    nativeBuildInputs = [
      pkgs.rustPlatform.cargoSetupHook
      pkgs.rustc
      pkgs.cargo
      pkgs.wasm-bindgen-cli
      # rustc links wasm32 objects with lld.
      pkgs.llvmPackages.bintools
    ];

    buildPhase = ''
      runHook preBuild
      cargo build --release --locked --offline --target wasm32-unknown-unknown
      runHook postBuild
    '';

    installPhase = ''
      runHook preInstall
      for crate in target/wasm32-unknown-unknown/release/*.wasm; do
        name=$(basename "$crate" .wasm)
        wasm-bindgen "$crate" --target web --out-dir "$out/$name" --out-name "$name"
      done
      runHook postInstall
    '';
  };
in
{
  inherit native wasm;
}
