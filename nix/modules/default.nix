# Rust module crates: native tests, and wasm-bindgen builds for the browser.
{ pkgs, lib }:
let
  src = ../../modules;
  cargoLock.lockFile = ../../modules/Cargo.lock;

  # Native build, so `nix flake check` runs the crates' own tests.
  native = pkgs.rustPlatform.buildRustPackage {
    pname = "askcos-modules";
    version = "0.1.0";
    inherit src cargoLock;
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
