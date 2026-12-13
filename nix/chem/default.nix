# The chemistry module: RDKit and rdchiral_cpp compiled to one WASM module
# with Emscripten. rdchiral_cpp follows the flake input.
#
# RDKit's version is a variant, because it is not free: a chirality-aware
# Morgan fingerprint is not stable across releases, so the version the
# candidate uses decides whether its model input can match upstream's
# (PLAN.md, settled decision 2). `chem` is the default variant and the one the
# checks use; `chem.variants` holds the others, so a version can be built and
# measured without changing what everything else depends on.
{ pkgs, lib, rdchiralSrc, forwardWeights }:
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

    # What upstream's planners and gateway run on every platform: the
    # `rdkit==2026.3.6` wheel in `corePip` (nix/upstream/modules.nix). The
    # planners canonicalise every precursor with it, and it rejects molecules
    # the 2020/2021 releases accept and spells others differently, so a search
    # has to ask this one to name the chemicals upstream names.
    "2026.03.6" = buildRdkit {
      version = "2026.03.6";
      hash = "sha256-JP0ioYCM5jpoURh06kAFMKfjSMPaLsHBRxcKpbXZnvM=";
      # This release clones better-enums at configure time; hand it the
      # source instead, at the tag its CMakeLists names.
      extraCmakeFlags = [
        "-DFETCHCONTENT_SOURCE_DIR_BETTER_ENUMS=${pkgs.fetchFromGitHub {
          owner = "aantron";
          repo = "better-enums";
          rev = "0.11.3";
          hash = "sha256-UYldCOkRTySc78oEOJzgoY9h2lB386W/D5Rz3KjVCO8=";
        }}"
      ];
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

  # rdchiral_cpp with its outcome set made libstdc++'s. It hands a template's
  # outcomes back in the iteration order of a `std::unordered_set`, which is
  # the standard library's business: upstream's build is GCC's libstdc++, and
  # Emscripten's is libc++, so the same outcomes came back in another order
  # and exactly tied ones reached a search the other way round. `gnu_order.hpp`
  # is libstdc++'s table as far as order goes; `orderCheck` holds it to the
  # real one. Only the string sets are replaced: the sets of integers in
  # rdchiral are asked whether they contain something and never walked.
  rdchiralOrdered = pkgs.runCommand "rdchiral-cpp-gnu-order" { } ''
    mkdir -p $out
    cp -r ${rdchiralSrc}/rdchiral $out/rdchiral
    chmod -R u+w $out
    cp ${./gnu_order.hpp} $out/rdchiral/gnu_order.hpp
    for source in reaction.cpp clean.cpp clean.hpp; do
      substituteInPlace $out/rdchiral/$source \
        --replace-fail "std::unordered_set<std::string>" "gnu_order::string_set"
      # Each names the type, and not each includes a header that would bring it.
      { echo '#include "rdchiral/gnu_order.hpp"'; cat $out/rdchiral/$source; } > with-include
      mv with-include $out/rdchiral/$source
    done
    if grep -rn --exclude=gnu_order.hpp "unordered_set<std::string>" $out/rdchiral; then
      echo "a set of strings is left that still has libc++'s order" >&2
      exit 1
    fi
  '';

  # The same operations through `gnu_order::string_set` and through
  # libstdc++'s own set, which needs GCC to mean anything.
  orderCheck = pkgs.runCommand "gnu-order-check" { nativeBuildInputs = [ pkgs.gcc ]; } ''
    g++ -std=c++20 -O1 -Wall -Wextra -Werror -I${./.} ${./gnu_order_test.cpp} -o check
    ./check | tee $out
  '';

  # rdchiral's own cases whose outcomes a release spells another way than the
  # text the cases were written with: the same molecules, checked as such by
  # `test.mjs`. 2026 writes the slashes of the two stilbenes the other way up.
  respelled = { "2026.03.6" = 2; };

  buildChem = version: rdkit: pkgs.stdenv.mkDerivation {
    pname = "askcos-chem-wasm";
    version = "0.1.0";
    # Only what this module is made of, so that work on the gateway's module
    # beside it does not rebuild the one every measurement was made with.
    src = lib.fileset.toSource { root = ./.; fileset = lib.fileset.unions [ ./chem.cpp ./test.mjs ]; };

    nativeBuildInputs = [ emscripten pkgs.nodejs ];
    dontStrip = true;
    dontFixup = true;

    buildPhase = ''
      runHook preBuild
      ${emSetup}
      mkdir -p out
      em++ -std=c++20 ${cxxFlags} \
        -I${rdkit}/include/rdkit -I${rdkit.boost.dev}/include -I${rdchiralOrdered} \
        -DRDK_BUILD_COORDGEN_SUPPORT=OFF \
        chem.cpp \
        ${rdchiralOrdered}/rdchiral/{rdkit_helper,clean,bonds,chiral,reactants,reaction,smarts_util,template_extractor}.cpp \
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
      node test.mjs out/chem.mjs ${rdchiralSrc}/test/test_rdchiral_cases.json \
        ${toString (respelled.${version} or 0)}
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

  variants = lib.mapAttrs buildChem rdkits;

  # What upstream's gateway does with RDKit in its own process: see
  # `gateway.cpp`. One module more, so that the two a search runs on stay the
  # bytes that were measured.
  buildGateway = rdkit: pkgs.stdenv.mkDerivation {
    pname = "askcos-gateway-chem-wasm";
    version = "0.1.0";
    src = lib.fileset.toSource { root = ./.; fileset = lib.fileset.unions [ ./gateway.cpp ./gateway_test.mjs ]; };

    nativeBuildInputs = [ emscripten pkgs.nodejs ];
    dontStrip = true;
    dontFixup = true;

    buildPhase = ''
      runHook preBuild
      ${emSetup}
      mkdir -p out
      em++ -std=c++20 ${cxxFlags} \
        -I${rdkit}/include/rdkit -I${rdkit.boost.dev}/include \
        -DRDK_BUILD_COORDGEN_SUPPORT=OFF \
        gateway.cpp \
        ${rdkit}/lib/*.a \
        -lembind \
        -sMODULARIZE=1 -sEXPORT_ES6=1 -sEXPORT_NAME=createGatewayChemModule \
        -sENVIRONMENT=web,worker,node \
        -sALLOW_MEMORY_GROWTH=1 -sINITIAL_MEMORY=64MB -sSTACK_SIZE=4MB \
        -o out/chem.mjs
      runHook postBuild
    '';

    doCheck = true;
    checkPhase = ''
      runHook preCheck
      node gateway_test.mjs out/chem.mjs
      runHook postCheck
    '';

    installPhase = ''
      runHook preInstall
      mkdir -p $out
      cp out/chem.mjs out/chem.wasm $out/
      runHook postInstall
    '';
  };

  # The forward predictor's chemistry: see `forward.cpp`. A module of its
  # own, so that the worker that holds it can be ended. It is checked against
  # what upstream's own code made of the corpus, which the weights'
  # derivation recorded.
  buildForward = rdkit: pkgs.stdenv.mkDerivation {
    pname = "askcos-forward-chem-wasm";
    version = "0.1.0";
    src = lib.fileset.toSource { root = ./.; fileset = lib.fileset.unions [ ./forward.cpp ./forward_test.mjs ]; };

    nativeBuildInputs = [ emscripten pkgs.nodejs ];
    dontStrip = true;
    dontFixup = true;

    buildPhase = ''
      runHook preBuild
      ${emSetup}
      mkdir -p out
      em++ -std=c++20 ${cxxFlags} \
        -I${rdkit}/include/rdkit -I${rdkit.boost.dev}/include \
        -DRDK_BUILD_COORDGEN_SUPPORT=OFF \
        forward.cpp \
        ${rdkit}/lib/*.a \
        -lembind \
        -sMODULARIZE=1 -sEXPORT_ES6=1 -sEXPORT_NAME=createForwardChemModule \
        -sEXPORTED_RUNTIME_METHODS=HEAPU8 \
        -sENVIRONMENT=web,worker,node \
        -sALLOW_MEMORY_GROWTH=1 -sINITIAL_MEMORY=64MB -sSTACK_SIZE=4MB \
        -o out/chem.mjs
      runHook postBuild
    '';

    doCheck = true;
    checkPhase = ''
      runHook preCheck
      node forward_test.mjs out/chem.mjs ${forwardWeights}
      runHook postCheck
    '';

    installPhase = ''
      runHook preInstall
      mkdir -p $out
      cp out/chem.mjs out/chem.wasm $out/
      runHook postInstall
    '';
  };

  # The atom mapper's chemistry: see `mapper.cpp`. A module of its own, for
  # the forward predictor's reasons. Its own test is of the string handling
  # and of cases worked by hand; whether it is upstream's is held to a
  # recording of upstream's own interpreter, in `nix/atom_map_rxnmapper`.
  buildMapper = rdkit: pkgs.stdenv.mkDerivation {
    pname = "askcos-mapper-chem-wasm";
    version = "0.1.0";
    src = lib.fileset.toSource { root = ./.; fileset = lib.fileset.unions [ ./mapper.cpp ./mapper_test.mjs ]; };

    nativeBuildInputs = [ emscripten pkgs.nodejs ];
    dontStrip = true;
    dontFixup = true;

    buildPhase = ''
      runHook preBuild
      ${emSetup}
      mkdir -p out
      em++ -std=c++20 ${cxxFlags} \
        -I${rdkit}/include/rdkit -I${rdkit.boost.dev}/include \
        -DRDK_BUILD_COORDGEN_SUPPORT=OFF \
        mapper.cpp \
        ${rdkit}/lib/*.a \
        -lembind \
        -sMODULARIZE=1 -sEXPORT_ES6=1 -sEXPORT_NAME=createMapperChemModule \
        -sEXPORTED_RUNTIME_METHODS=HEAPU8 \
        -sENVIRONMENT=web,worker,node \
        -sALLOW_MEMORY_GROWTH=1 -sINITIAL_MEMORY=64MB -sSTACK_SIZE=4MB \
        -o out/chem.mjs
      runHook postBuild
    '';

    doCheck = true;
    checkPhase = ''
      runHook preCheck
      node mapper_test.mjs out/chem.mjs
      runHook postCheck
    '';

    installPhase = ''
      runHook preInstall
      mkdir -p $out
      cp out/chem.mjs out/chem.wasm $out/
      runHook postInstall
    '';
  };

  # The default tracks the RDKit the committed recording was made with, which
  # is what makes the comparison exact: at the same version a fingerprint
  # difference is a failure rather than an allowance, and the comparator says
  # so. When a recording at upstream's own 2020.09.5 pin exists (it needs
  # x86_64-linux; see PLAN.md), change this to it — that variant is built and
  # tested too, and measured just as clean against today's recording.
  default = "2021.03.5";

  # Upstream is not on one RDKit, so neither is the port. The model services
  # run the old pin, which is what decides a fingerprint; the planners run the
  # current wheel, which is what decides whether a precursor is a molecule at
  # all and how it is spelled. `planner` is the module a search asks those two
  # questions of. Two copies of RDKit is the cost of naming the chemicals
  # upstream names: on the fermenter, 361 of 13,630 molecules a search met
  # were ones the old release reads and the planners' release refuses.
  planner = "2026.03.6";
in
variants.${default} // {
  inherit variants orderCheck;
  planner = variants.${planner};
  # Upstream's gateway is on the planners' release (`Dockerfile_app`).
  gateway = buildGateway rdkits.${planner};
  # Upstream's WLDN5 service is on the model services' release, as the
  # default is. `forwardVariants` holds the others: the one at nixpkgs'
  # release is the one the recording was made with, and so the one whose
  # build holds every product to upstream's.
  forward = buildForward rdkits.${default};
  # The mapper's, at the default and at the release upstream's service pins.
  # Only the two old releases: `mapper.cpp` calls the SMILES writer as they
  # declare it.
  mapper = buildMapper rdkits.${default};
  mapperVariants = lib.mapAttrs (_: buildMapper) (lib.getAttrs [ "2020.09.5" "2021.03.5" ] rdkits);
  forwardVariants = lib.mapAttrs (_: buildForward) rdkits;
}
