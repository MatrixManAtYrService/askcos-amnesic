# RDKit built for WASM, at a version we choose.
#
# This is a function rather than one derivation because the version matters to
# equivalence: a chirality-aware Morgan fingerprint is not stable across RDKit
# releases, so the candidate has to be able to meet upstream's pin. See
# PLAN.md, settled decision 2.
#
# `boost` is a parameter for the same reason the version is: the releases that
# upstream pins predate the boost in nixpkgs by five years, and old RDKit uses
# headers that boost has since removed.
{ pkgs, lib }:

{ version
  # Omit both to take the version's release tarball from GitHub; nixpkgs'
  # own rdkit passes its src and patches instead.
, hash ? null
, src ? pkgs.fetchFromGitHub {
    owner = "rdkit";
    repo = "rdkit";
    rev = "Release_${lib.replaceStrings [ "." ] [ "_" ] version}";
    inherit hash;
  }
, patches ? [ ]
, boost ? pkgs.boost
  # Extra -D flags, for options that exist in some releases and not others.
, extraCmakeFlags ? [ ]
  # Applied after the shared patches below.
, extraPostPatch ? ""
}:
let
  emscripten = pkgs.emscripten;

  # Emscripten wants a writable cache; start from the prebuilt one.
  emSetup = ''
    export EM_CACHE=$TMPDIR/emcache
    cp -r ${emscripten}/share/emscripten/cache $EM_CACHE
    chmod -R u+w $EM_CACHE
    export HOME=$TMPDIR
  '';
in
pkgs.stdenv.mkDerivation {
  pname = "rdkit-wasm";
  inherit version src patches;

  nativeBuildInputs = [ emscripten pkgs.cmake pkgs.python3 ];
  dontUseCmakeConfigure = true;
  dontStrip = true;
  dontFixup = true;

  postPatch = ''
    ln -s ${pkgs.rapidjson} External/rapidjson-1.1.0
    # RDKit defines RDK_USE_STANDALONE_ZLIB whenever boost iostreams is off,
    # whether or not zlib was found, and PNGParser.cpp then needs zlib.h.
    # Emscripten's zlib is a downloaded port, so make the define follow the
    # find_package result: the WASM build has no PNG metadata support.
    if grep -q 'add_definitions("-DRDK_USE_STANDALONE_ZLIB")' \
        Code/GraphMol/FileParsers/CMakeLists.txt; then
      substituteInPlace Code/GraphMol/FileParsers/CMakeLists.txt \
        --replace-fail \
          'add_definitions("-DRDK_USE_STANDALONE_ZLIB")' \
          'if(ZLIB_FOUND)
    add_definitions("-DRDK_USE_STANDALONE_ZLIB")
  endif()'
    fi

    # Catch2 is only used by the C++ tests, which are off; don't fetch it.
    substituteInPlace CMakeLists.txt \
      --replace-quiet "find_package(Catch2 3 QUIET)" "set(Catch2_FOUND TRUE)"
  '' + extraPostPatch;

  configurePhase = ''
    runHook preConfigure
    ${emSetup}
    emcmake cmake -S . -B build \
      -DCMAKE_BUILD_TYPE=Release \
      -DCMAKE_INSTALL_PREFIX=$out \
      -DCMAKE_CXX_FLAGS="-fwasm-exceptions -O2 -DNDEBUG" \
      -DCMAKE_C_FLAGS="-O2 -DCOMPILE_ANSI_ONLY" \
      -DBoost_DIR=${boost.dev}/lib/cmake/Boost-${boost.version} \
      -DBoost_INCLUDE_DIR=${boost.dev}/include \
      -DCMAKE_FIND_ROOT_PATH_MODE_PACKAGE=BOTH \
      -DCMAKE_DISABLE_FIND_PACKAGE_ZLIB=ON \
      -DRDK_INSTALL_INTREE=OFF \
      -DRDK_INSTALL_STATIC_LIBS=ON \
      -DRDK_BUILD_PYTHON_WRAPPERS=OFF \
      -DRDK_BUILD_CPP_TESTS=OFF \
      -DRDK_BUILD_MINIMAL_LIB=OFF \
      -DRDK_BUILD_CFFI_LIB=OFF \
      -DRDK_BUILD_SWIG_WRAPPERS=OFF \
      -DRDK_BUILD_PGSQL=OFF \
      -DRDK_BUILD_FUZZ_TARGETS=OFF \
      -DRDK_BUILD_AVALON_SUPPORT=OFF \
      -DRDK_BUILD_CAIRO_SUPPORT=OFF \
      -DRDK_BUILD_CHEMDRAW_SUPPORT=OFF \
      -DRDK_BUILD_COORDGEN_SUPPORT=OFF \
      -DRDK_BUILD_MAEPARSER_SUPPORT=OFF \
      -DRDK_BUILD_FREESASA_SUPPORT=OFF \
      -DRDK_BUILD_FREETYPE_SUPPORT=OFF \
      -DRDK_BUILD_INCHI_SUPPORT=OFF \
      -DRDK_BUILD_XYZ2MOL_SUPPORT=OFF \
      -DRDK_BUILD_YAEHMOP_SUPPORT=OFF \
      -DRDK_BUILD_DESCRIPTORS3D=OFF \
      -DRDK_BUILD_PUBCHEMSHAPE_SUPPORT=OFF \
      -DRDK_BUILD_RINGFAMILIES_SUPPORT=OFF \
      -DRDK_BUILD_SLN_SUPPORT=OFF \
      -DRDK_BUILD_THREADSAFE_SSS=OFF \
      -DRDK_TEST_MULTITHREADED=OFF \
      -DRDK_USE_BOOST_SERIALIZATION=OFF \
      -DRDK_USE_BOOST_IOSTREAMS=OFF \
      -DRDK_USE_BOOST_STACKTRACE=OFF \
      -DRDK_OPTIMIZE_POPCNT=OFF \
      -DRDK_USE_FLEXBISON=OFF \
      -DRDK_USE_URF=OFF${lib.concatMapStrings (flag: " \\\n      ${flag}") extraCmakeFlags}
    runHook postConfigure
  '';

  buildPhase = ''
    runHook preBuild
    cmake --build build -j$NIX_BUILD_CORES
    runHook postBuild
  '';

  installPhase = ''
    runHook preInstall
    cmake --install build
    runHook postInstall
  '';

  # The headers the module is compiled against have to be the same ones.
  passthru = { inherit boost; };
}
