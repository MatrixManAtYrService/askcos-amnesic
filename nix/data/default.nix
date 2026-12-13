# The data a page uses, as a host serves it: `manifest.json` and
# `chunks/<sha256>`. See `amnesic/data.mjs` for the format and PLAN.md, "A
# link that builds a local world", for why.
#
# One derivation a dataset, so that a change to one does not cut a gigabyte
# of another again, and `of names` joins the ones a deployment carries.
{ pkgs, lib, weights, pricerFixture }:
let
  # A page with the set loaded and one step asked of it, by
  # `performance.measureUserAgentSpecificMemory()` in a headless browser on a
  # laptop (docs/equivalence/pistachio.md, reaxys.md). The page's guard reads
  # these from the manifest.
  measuredMemory = { bkms_metabolic = 1150000000; pistachio = 4410000000; reaxys = 1450000000; };
  sets = { inherit (weights.templateRelevance) bkms_metabolic pistachio reaxys; };
  # The condition recommender's WASM memory with the model loaded, as its
  # worker reported it in a browser (docs/equivalence/context_recommender.md):
  # the weights once, and little else. The worker's own heap is not in it.
  contextMemory = 156303360;
  # The forward predictor's two WASM memories with both models loaded, as
  # its worker reported them in a browser (docs/equivalence/forward_wldn5.md).
  forwardMemory = 109510656;
  # The atom mapper's two WASM memories as its worker reported them in a
  # browser (docs/equivalence/atom_map_rxnmapper.md): the tokenizer and
  # mapping's, and its own RDKit's. ONNX Runtime's own memory, with a 3 MB
  # graph in it, is not in this figure.
  mapperMemory = 68288512;

  # manifest.mjs beside the two files it imports.
  tool = pkgs.runCommand "amnesic-manifest-tool" { } ''
    mkdir -p $out
    cp ${./manifest.mjs} $out/manifest.mjs
    cp ${../../amnesic/data.mjs} $out/data.mjs
    cp ${../../amnesic/digest.mjs} $out/digest.mjs
  '';
  node = lib.getExe pkgs.nodejs;

  part = spec: pkgs.runCommand "amnesic-data-${spec.name}" { } ''
    ${node} ${tool}/manifest.mjs part ${pkgs.writeText "${spec.name}-spec.json" (builtins.toJSON spec)} $out
  '';

  templateSet = set: part {
    inherit (set) name licence tier;
    kind = "template_set";
    derived_from = { name = "${set.name}.mar"; url = set.file.url; sha256 = set.file.outputHash; };
    memory = measuredMemory.${set.name};
    files = lib.genAttrs' [ "model.onnx" "meta.json" "templates.jsonl" ]
      (file: lib.nameValuePair "model/${set.name}/${file}" "${set.onnx}/${file}");
  };

  parts = lib.mapAttrs (_: templateSet) sets // {
    fast_filter = part {
      name = "fast_filter";
      kind = "filter";
      inherit (weights.fastFilter) licence;
      tier = "open";
      derived_from = { name = "askcos2 fast_filter, data/models/fast_filter/1"; };
      files = {
        "filter/meta.json" = "${weights.fastFilter.weights}/meta.json";
        "filter/weights.bin" = "${weights.fastFilter.weights}/weights.bin";
      };
    };
    scscore = part {
      name = "scscore";
      kind = "scorer";
      inherit (weights.scscore) licence;
      tier = "open";
      derived_from = { name = "askcos2 scscore, data/model_1024bool.pickle"; };
      files = {
        "scorer/meta.json" = "${weights.scscore.weights}/meta.json";
        "scorer/weights.bin" = "${weights.scscore.weights}/weights.bin";
      };
    };
    # A module of upstream's that came with data of its own. It is no
    # search's, so a page fetches it only where a visitor asked for it.
    # `memory` is its own worker's with it loaded, and not the page's.
    context_recommender = part {
      name = "context_recommender";
      kind = "module";
      does = "reaction conditions for a reaction (the v1 model)";
      inherit (weights.contextRecommender) licence tier;
      derived_from = {
        name = "askcos2 context_recommender, v1.tar.gz";
        url = weights.contextRecommender.file.url;
        sha256 = weights.contextRecommender.file.outputHash;
      };
      memory = contextMemory;
      files = {
        "context/meta.json" = "${weights.contextRecommender.weights}/meta.json";
        "context/weights.bin" = "${weights.contextRecommender.weights}/weights.bin";
      };
    };
    # The forward predictor: both of its trained models, which are 10 MB
    # each. `memory` is its worker's two WASM memories with it loaded: the
    # networks' and its own RDKit's.
    forward_wldn5 = part {
      name = "forward_wldn5";
      kind = "module";
      does = "the product of a reaction, from its reactants (WLDN5, both trained models)";
      inherit (weights.forwardWldn5) licence tier;
      derived_from = {
        name = "askcos2 forward_predictor/wldn5, its data/";
        url = "https://gitlab.com/mlpds_mit/askcosv2/forward_predictor/wldn5";
        sha256 = weights.forwardWldn5.source.narHash;
      };
      memory = forwardMemory;
      files = {
        "forward/meta.json" = "${weights.forwardWldn5.weights}/meta.json";
        "forward/weights.bin" = "${weights.forwardWldn5.weights}/weights.bin";
      };
    };
    # The atom mapper: IBM's RXNMapper as a 3 MB graph and its vocabulary.
    # What one step's reacting atoms are made with.
    atom_map_rxnmapper = part {
      name = "atom_map_rxnmapper";
      kind = "module";
      does = "the atoms that change in each precursor of one step (IBM RXNMapper)";
      inherit (weights.atomMapRxnmapper) licence tier;
      derived_from = {
        name = "rxnmapper 0.3.0 (PyPI), models/transformers/albert_heads_8_uspto_all_1310k";
        url = weights.atomMapRxnmapper.wheel.url;
        sha256 = weights.atomMapRxnmapper.wheel.outputHash;
      };
      memory = mapperMemory;
      files = {
        "mapper/meta.json" = "${weights.atomMapRxnmapper.weights}/meta.json";
        "mapper/model.onnx" = "${weights.atomMapRxnmapper.weights}/model.onnx";
      };
    };
    # Six rows, so that a page with nothing else answers. The real catalogue
    # is built from Mongo by the verification flow and laid over this
    # (`manifest.mjs lay`).
    buyables = part {
      name = "buyables";
      kind = "catalogue";
      licence = "a fixture of this repository";
      tier = "open";
      derived_from = { name = "nix/pricer fixture"; };
      files = { "catalogue.parquet" = "${pricerFixture}/catalogue.parquet"; };
    };
  };

  # -- the buyables, a vendor at a time --------------------------------------------
  # The four files upstream seeds its collection from
  # (askcos2_core's scripts/download_data.sh, and deploy.sh for the order,
  # which decides whose row is kept). Upstream publishes no checksums; these
  # are of the files as fetched on 2026-12-09, which convert to the 739,719
  # rows its hosted instance reports.
  seedFile = name: url: sha256: pkgs.fetchurl { name = "${name}.json.gz"; inherit url sha256; };
  seed = [
    { name = "mcule_buyables_fd2.json.gz"; file = seedFile "mcule-buyables"
        "https://www.dropbox.com/scl/fi/1ikitf6n1lylyq3eroqxp/mcule_buyables_fd2_prop_new.json.gz?rlkey=2rjslc4n7gvvplsznx05vom4i&dl=1"
        "15dslkgia4r9174hvzz8vv18q1iwyqn406wxg7qajiy2cjzg73sr"; }
    { name = "chembridge_buyables.json.gz"; file = seedFile "chembridge-buyables"
        "https://www.dropbox.com/scl/fi/v5jayotulkdueiebck39g/chembridge_buyables_prop_new.json.gz?rlkey=zj3ncebc29ohzmhenj8fmeeo2&dl=1"
        "11rg8vkm6x3v60aw6b5lkihsr4plw2p8dazk5xfss7d52zd7mk94"; }
    { name = "chemspace_buyables_2026Oct.json.gz"; file = seedFile "chemspace-buyables"
        "https://www.dropbox.com/scl/fi/s1b4xmfeuycbryphea4jr/chemspace_buyables_2026Oct.json.gz?rlkey=gtt55g5nh35oc9s3z85lm7iju&st=mo7avd9f&dl=1"
        "1ksdmi1g6fnjpc49glf80h60av9fhaawnv9zcvay7yspil50ll6a"; }
    { name = "buyables.json.gz"; file = seedFile "buyables-2017"
        "https://www.dropbox.com/scl/fi/jaqo5r8jji7n19ijrohj1/buyables_ori_prop_new2.json.gz?rlkey=lnbcj7t1ygrjgqi3g7a7vshz2&st=krp61fnf&dl=1"
        "135idcmffcb1yhgjyw7wy0n2cmv56dya2bi3w7w3cdzm6cz4qrpz"; }
  ];
  # The conversion is the verification flow's own, so that the file a page
  # reads is made by the code that was checked against the collection.
  converter = pkgs.runCommand "amnesic-buyables-converter" { } ''
    mkdir -p $out/askcos_verify
    cp ${../../verify/askcos_verify/__init__.py} $out/askcos_verify/__init__.py
    cp ${../../verify/askcos_verify/buyables.py} $out/askcos_verify/buyables.py
    cp ${../../verify/askcos_verify/seed.py} $out/askcos_verify/seed.py
    cp ${./catalogue.py} $out/catalogue.py
  '';
  byVendor = pkgs.runCommand "amnesic-buyables-by-vendor"
    { nativeBuildInputs = [ (pkgs.python312.withPackages (ps: [ ps.pyarrow ])) ]; } ''
    mkdir -p $out
    PYTHONPATH=${converter} python ${converter}/catalogue.py $out \
      ${lib.concatMapStringsSep " " (one: "${one.name}=${one.file}") seed}
  '';
  # A vendor's rows, under the code upstream gives them as `source`.
  vendors = {
    chembridge = { source = "CB"; from = "ChemBridge"; };
    chemspace = { source = "CS"; from = "ChemSpace"; };
    emolecules = { source = "EM"; from = "eMolecules"; };
    labnetwork = { source = "LN"; from = "LabNetwork"; };
    mcule = { source = "MC"; from = "Mcule"; };
    sigma_aldrich = { source = "SA"; from = "Sigma-Aldrich"; };
  };
  vendorPart = name: vendor: part {
    inherit name;
    inherit (vendor) source;
    kind = "catalogue";
    licence = "${vendor.from}'s catalogue as ASKCOS publishes it; the vendor's terms are not published";
    tier = "vendor";
    derived_from = { name = "upstream's buyables seed, the rows whose source is ${vendor.source}"; };
    files = { "catalogue/${vendor.source}.parquet" = "${byVendor}/${vendor.source}.parquet"; };
  };
  vendorParts = lib.mapAttrs vendorPart vendors;

  # -- the precedents: how often a chemical is seen in a set's reactions -------------
  # Upstream's historian (`utils/historian.py`) is one collection seeded from
  # a file a reaction corpus, each row a chemical, the corpus it was counted
  # in and two counts. A lookup sums the rows of a chemical, over the corpora
  # asked for or over all. Here each file is a dataset a visitor takes or
  # leaves, as each vendor's catalogue is.
  #
  # Upstream's key is the chemical's SMILES or, in the Reaxys file, the md5
  # of it as a decimal number, and a lookup asks for either. Here every row
  # is keyed by the upper 64 bits of that md5: one schema for every file, no
  # structure in any of them, and the largest file 148 MB where it would be
  # 347 MB under upstream's key. The build fails if two chemicals of a file
  # share a key. A chemical that is in no file answers as one that is with a
  # chance of the file's rows over 2^64.
  #
  # `named` is the corpus as upstream's rows name it, which is what a lookup
  # filters by. It is not always the template set's name: BKMS's rows say
  # `bkms` and its template set is `bkms_metabolic`.
  # `expect` are chemicals whose counts are known from elsewhere.
  precedentSeed = {
    precedents_bkms = {
      named = "bkms"; hashed = false; tier = "open"; from = "BKMS";
      file = seedFile "historian-bkms"
        "https://www.dropbox.com/scl/fi/rdp6h7zbt4r10g2ks7qjc/historian.bkms_metabolic.json.gz?rlkey=yciksi7hosoqdon23o0zrkty6&dl=1"
        "146b1efc37637628872dcc664d81687bc03a0400d0f06d2ff17a4c76b3e4ff26";
      # What upstream's gateway answered on the fermenter (docs/equivalence/routes.md).
      expect = [ { smiles = "CCO"; as_reactant = 7; as_product = 3; } ];
    };
    precedents_pistachio = {
      named = "pistachio"; hashed = false; tier = "unverified"; from = "NextMove's Pistachio";
      file = seedFile "historian-pistachio"
        "https://www.dropbox.com/scl/fi/uf4kn1ltuyjrt78nrgkej/historian.pistachio.json.gz?rlkey=h6tmamfp5hdszon7npnqbn6bm&dl=1"
        "472077b89958ed1316fd6f9a728268241e71e09b3d1a731d153bc5637e003ac0";
      expect = [ ];
    };
    precedents_reaxys = {
      named = "reaxys"; hashed = true; tier = "unverified"; from = "Reaxys";
      file = seedFile "historian-reaxys"
        "https://www.dropbox.com/scl/fi/q1895i8f3rnjywa1n6d35/chemicals.json.gz?rlkey=vm63mwm29h1oc63pzqmk9qm87&dl=1"
        "4142698581940f93c49cc59129ace67df0eeaa280a4d4339c6aef498204ed92a";
      # What a guest at askcos.mit.edu was shown for 4-aminophenol, 2026-12-07
      # (docs/equivalence/guest.md).
      expect = [ { smiles = "Nc1ccc(O)cc1"; as_reactant = 9262; as_product = 2078; } ];
    };
  };
  precedentKey = text: "('0x' || substr(md5(${text}), 1, 16))::ubigint";
  precedentFile = name: one: pkgs.runCommand "amnesic-${name}" { nativeBuildInputs = [ pkgs.duckdb ]; } ''
    mkdir -p $out
    export HOME=$TMPDIR
    duckdb -bail -c "
      set preserve_insertion_order = false;
      create table seed as select smiles, as_reactant::integer as as_reactant, as_product::integer as as_product, template_set
        from read_json('${one.file}', format = 'array',
          columns = {smiles: 'VARCHAR', as_reactant: 'BIGINT', as_product: 'BIGINT', template_set: 'VARCHAR'});
      select error('a row of another corpus than ${one.named}') from seed where template_set is distinct from '${one.named}' limit 1;
      select error('a row keyed otherwise than this file is said to be: ' || smiles) from seed
        where regexp_full_match(smiles, '[0-9]{1,39}') is distinct from ${lib.boolToString one.hashed} limit 1;
      create table keyed as select
        ${if one.hashed then "(smiles::uhugeint >> 64)::ubigint" else precedentKey "smiles"} as k, smiles, as_reactant, as_product from seed;
      select error('two chemicals share a 64-bit key')
        where (select count(distinct smiles) from keyed) <> (select count(distinct k) from keyed);
      ${lib.concatMapStrings (e: ''
        select error('${e.smiles} is not ${toString e.as_reactant} and ${toString e.as_product}')
          where (select (sum(as_reactant), sum(as_product)) from keyed where k = ${precedentKey "'${e.smiles}'"})
            is distinct from (${toString e.as_reactant}, ${toString e.as_product});
      '') one.expect}
      copy (select k, as_reactant, as_product from keyed order by k) to '$out/${one.named}.parquet' (format parquet, compression zstd);
      copy (select count(*) as \"rows\", count(distinct k) as chemicals from keyed) to '$out/census.json' (format json);
    "
  '';
  precedentFiles = lib.mapAttrs precedentFile precedentSeed;
  precedentPart = name: one: part {
    inherit name;
    inherit (one) tier named;
    kind = "precedents";
    licence = "counts from ${one.from}'s reactions, as ASKCOS publishes them, by a hash of the chemical; the terms are not stated";
    derived_from = { name = baseNameOf one.file.url; url = one.file.url; sha256 = one.file.outputHash; };
    files = { "precedents/${one.named}.parquet" = "${precedentFiles.${name}}/${one.named}.parquet"; };
  };
  precedentParts = lib.mapAttrs precedentPart precedentSeed;

  always = [ "fast_filter" "scscore" ];

  # `of { sets, sources }`: a manifest over the named template sets and
  # everything a search needs beside them. `sources` are addresses, relative
  # ones against the manifest's own.
  #
  # `catalogues` names the buyables: the six-row fixture unless said, which a
  # run lays its own over; `allCatalogues` for the vendors'.
  # `precedents` names the precedent counts: none unless said.
  # `modules` names the modules with data of their own: none unless said.
  of = { sets, catalogues ? [ "buyables" ], precedents ? [ ], modules ? [ ], sources ? [ "data/" ] }: pkgs.runCommand "amnesic-data" { } ''
    ${node} ${tool}/manifest.mjs join $out ${pkgs.writeText "sources.json" (builtins.toJSON sources)} \
      ${lib.concatMapStringsSep " " (name: "${(parts // vendorParts // precedentParts).${name}}") (sets ++ always ++ catalogues ++ precedents ++ modules)}
  '';

  # A data directory as a host serves it, from `of`'s output: the chunks,
  # and the manifest saying they are beside it. Shell text; `$1` of the
  # function is the directory to fill, which must exist and be empty.
  mirror = made: ''
    ln -s ${made}/chunks "$1/chunks"
    ${node} ${tool}/manifest.mjs sources ${made}/manifest.json "$1/manifest.json" ./
  '';
  # `resource <manifest.json> <out.json> <address> ...`
  resource = pkgs.writeShellScript "amnesic-data-sources" ''
    exec ${node} ${tool}/manifest.mjs sources "$@"
  '';

  # `lay <manifest.json> <out dir> served/path=file ...`
  lay = pkgs.writeShellScript "amnesic-data-lay" ''
    exec ${node} ${tool}/manifest.mjs lay "$@"
  '';

  # The fetch, the store, the manifest's own checks and the profile, with no
  # network.
  check = pkgs.runCommand "amnesic-data-check" { nativeBuildInputs = [ pkgs.nodejs ]; } ''
    mkdir both
    cp ${../../amnesic/data.mjs} both/data.mjs
    cp ${../../amnesic/digest.mjs} both/digest.mjs
    cp ${../../amnesic/profile.mjs} both/profile.mjs
    cp ${../../amnesic/folder.mjs} both/folder.mjs
    node ${./check.mjs} both | tee $out
  '';
in
{
  inherit tool parts of lay check mirror resource;
  allSets = lib.attrNames sets;
  allCatalogues = lib.attrNames vendors;
  allPrecedents = lib.attrNames precedentSeed;
  allModules = [ "atom_map_rxnmapper" "context_recommender" "forward_wldn5" ];
  inherit byVendor precedentFiles;

  # A run's own catalogue, handed to a page as data it names: a manifest
  # with that file replaced, and its chunks, laid over the served ones.
  #
  # Shell text defining `lay_catalogue <catalogue.parquet> [--overlay]`,
  # which adds to `overlay`, a bash array the caller declared, in the form
  # `serve.mjs` reads, or with `--overlay` before each as `headless.mjs`
  # does. `manifest` is the served manifest's file and `under` the served
  # directory it is in, with its trailing slash, or nothing.
  layCatalogue = { manifest, under ? "" }: ''
    lay_catalogue() {
      local laid chunk
      laid=$(mktemp -d)
      ${lay} ${manifest} "$laid" "catalogue.parquet=$1"
      overlay+=(''${2:+"$2"} "${under}manifest.json=$laid/manifest.json")
      for chunk in "$laid"/chunks/*; do
        overlay+=(''${2:+"$2"} "${under}data/chunks/$(basename "$chunk")=$chunk")
      done
    }
  '';
}
