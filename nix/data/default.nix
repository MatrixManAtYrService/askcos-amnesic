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

  always = [ "fast_filter" "scscore" "buyables" ];

  # `of { sets, sources }`: a manifest over the named template sets and
  # everything a search needs beside them. `sources` are addresses, relative
  # ones against the manifest's own.
  of = { sets, sources ? [ "data/" ] }: pkgs.runCommand "amnesic-data" { } ''
    ${node} ${tool}/manifest.mjs join $out ${pkgs.writeText "sources.json" (builtins.toJSON sources)} \
      ${lib.concatMapStringsSep " " (name: "${parts.${name}}") (sets ++ always)}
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
