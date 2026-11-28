# The chemistry module: RDKit and rdchiral_cpp compiled to one WASM module
# with Emscripten. rdchiral_cpp follows the flake input.
#
# RDKit's version is a variant, because it is not free: a chirality-aware
# Morgan fingerprint is not stable across releases, so the version the
# candidate uses decides whether its model input can match upstream's
# (PLAN.md, settled decision 2). `chem` is the default variant and the one the
# checks use; `chem.variants` holds the others, so a version can be built and
# measured without changing what everything else depends on.
{ pkgs, lib, rdchiralSrc }:
let
  emscripten = pkgs.emscripten;

  emSetup = ''
    export EM_CACHE=$TMPDIR/emcache
    cp -r ${emscripten}/share/emscripten/cache $EM_CACHE
    chmod -R u+w $EM_CACHE
    export HOME=$TMPDIR
  '';

  # Both RDKit and rdchiral report errors by throwing.
  cxxFlags = "-fwasm-exceptions -O2 -DNDEBUG";

  buildRdkit = import ./rdkit.nix { inherit pkgs lib; };

  # Releases of this era add_subdirectory External/catch unconditionally and
  # download Catch2 v2 when it is not already there, C++ tests off or not.
  # CATCH_DIR only has to hold a catch.hpp; nothing links against it here.
  #
  eraFlags = [ "-DCATCH_DIR=${pkgs.catch2}/include/catch2" ];

  # These releases build two WASM-only drawing backends, MolDraw2DJS and
  # DrawTextJS, which include embind's headers. Current embind needs C++17 and
  # RDKit of this era asks for C++11 — and raising the standard is not an
  # option, because its own code uses std::binary_function, which C++17
  # removed. Nothing here draws molecules, and only RDKit's own MinimalLib
  # (off) uses these backends, so leave them out of the library.
  eraPostPatch = ''
    substituteInPlace Code/GraphMol/MolDraw2D/CMakeLists.txt \
      --replace-fail "  MolDraw2DJS.cpp DrawTextJS.cpp" ""
  '';

  rdkits = {
    # What nixpkgs carries, with its patches.
    "2025.03.6" = buildRdkit {
      inherit (pkgs.python3Packages.rdkit) version src patches;
    };

    # Upstream's own pin, from `conda install rdkit=2020.09.5` in
    # template_relevance's Dockerfile_cpu. boost178 is of the era: releases
    # this old use headers that current boost has removed.
    "2020.09.5" = buildRdkit {
      version = "2020.09.5";
      hash = "sha256-+NO5d+pqMUR+927+jFLousU2t+hmTB574qANIVSUi/k=";
      boost = pkgs.boost178;
      extraCmakeFlags = eraFlags;
      extraPostPatch = eraPostPatch;
    };

    # What the local native stack runs, and so what `golden/` was recorded
    # with: conda-forge has no osx-arm64 build of upstream's exact pin.
    "2021.03.5" = buildRdkit {
      version = "2021.03.5";
      hash = "sha256-knUTX+OANS8IK74T6UwERpNYuhSh0OESnViRvycki6k=";
      boost = pkgs.boost178;
      extraCmakeFlags = eraFlags;
      extraPostPatch = eraPostPatch;
    };
  };

  buildChem = rdkit: pkgs.stdenv.mkDerivation {
    pname = "askcos-chem-wasm";
    version = "0.1.0";
    src = ./.;

    nativeBuildInputs = [ emscripten pkgs.nodejs ];
    dontStrip = true;
    dontFixup = true;

    buildPhase = ''
      runHook preBuild
      ${emSetup}
      mkdir -p out
      em++ -std=c++20 ${cxxFlags} \
        -I${rdkit}/include/rdkit -I${rdkit.boost.dev}/include -I${rdchiralSrc} \
        -DRDK_BUILD_COORDGEN_SUPPORT=OFF \
        chem.cpp \
        ${rdchiralSrc}/rdchiral/{rdkit_helper,clean,bonds,chiral,reactants,reaction,smarts_util,template_extractor}.cpp \
        ${rdkit}/lib/*.a \
        -lembind \
        -sMODULARIZE=1 -sEXPORT_ES6=1 -sEXPORT_NAME=createChemModule \
        -sENVIRONMENT=web,worker,node \
        -sALLOW_MEMORY_GROWTH=1 -sINITIAL_MEMORY=64MB -sSTACK_SIZE=4MB \
        -o out/chem.mjs
      runHook postBuild
    '';

    doCheck = true;
    checkPhase = ''
      runHook preCheck
      node test.mjs out/chem.mjs ${rdchiralSrc}/test/test_rdchiral_cases.json
      runHook postCheck
    '';

    installPhase = ''
      runHook preInstall
      mkdir -p $out
      cp out/chem.mjs out/chem.wasm $out/
      runHook postInstall
    '';

    passthru = { inherit rdkit; };
  };

  variants = lib.mapAttrs (_: buildChem) rdkits;

  # The default tracks the RDKit the committed recording was made with, which
  # is what makes the comparison exact: at the same version a fingerprint
  # difference is a failure rather than an allowance, and the comparator says
  # so. When a recording at upstream's own 2020.09.5 pin exists (it needs
  # x86_64-linux; see PLAN.md), change this to it — that variant is built and
  # tested too, and measured just as clean against today's recording.
  default = "2021.03.5";
in
variants.${default} // { inherit variants; }
