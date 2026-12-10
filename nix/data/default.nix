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

  always = [ "fast_filter" "scscore" ];

  # `of { sets, sources }`: a manifest over the named template sets and
  # everything a search needs beside them. `sources` are addresses, relative
  # ones against the manifest's own.
  #
  # `catalogues` names the buyables: the six-row fixture unless said, which a
  # run lays its own over; `allCatalogues` for the vendors'.
  of = { sets, catalogues ? [ "buyables" ], sources ? [ "data/" ] }: pkgs.runCommand "amnesic-data" { } ''
    ${node} ${tool}/manifest.mjs join $out ${pkgs.writeText "sources.json" (builtins.toJSON sources)} \
      ${lib.concatMapStringsSep " " (name: "${(parts // vendorParts).${name}}") (sets ++ always ++ catalogues)}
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
    node ${./check.mjs} both | tee $out
  '';
in
{
  inherit tool parts of lay check mirror resource;
  allSets = lib.attrNames sets;
  allCatalogues = lib.attrNames vendors;
  inherit byVendor;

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
