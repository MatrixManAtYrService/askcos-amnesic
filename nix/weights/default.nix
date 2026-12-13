# Hash-pinned fetches of upstream model files.
#
# `bundle` says whether a file may go into the default static bundle; see
# "Licensing and provenance" in PLAN.md. `tier` is what the terms mean for
# handing the file on, in the words of `verify/askcos_verify/datasets.py`;
# it goes into the page's manifest (`nix/data`). Files with `hash = null` have not been
# fetched yet, so their terms and sizes are unconfirmed.
{ pkgs, inputs }:
let
  convertPython = pkgs.python3.withPackages (ps: [ ps.torch ps.onnx ps.onnxruntime ps.numpy ]);
  # scscore has no framework to export from, so it needs numpy and nothing else.
  numpyPython = pkgs.python3.withPackages (ps: [ ps.numpy ]);
  # fast_filter does have a framework: reading a TensorFlow checkpoint is
  # TensorFlow's job. RDKit is here for the probe fingerprints — see
  # convert_fast_filter.py on why they have to come from real reactions.
  # `tf2onnx` is deliberately absent: it segfaults on import on darwin, which
  # is what turned this model from a conversion into a port.
  tensorflowPython = pkgs.python3.withPackages (ps: [ ps.tensorflow ps.numpy ps.rdkit ]);
  # The condition recommender's weights are HDF5, which h5py reads; RDKit is
  # for the probes' fingerprints, as it is for fast_filter's.
  h5Python = pkgs.python3.withPackages (ps: [ ps.h5py ps.numpy ps.rdkit ]);

  # .mar -> { model.onnx, templates.jsonl, meta.json }
  convert = name: file: pkgs.runCommand "template-relevance-${name}-onnx"
    { nativeBuildInputs = [ pkgs.unzip convertPython ]; }
    ''
      mkdir mar
      unzip -q ${file} -d mar
      python ${./convert_templ_rel.py} mar $out
    '';

  mar = { name, url, hash, licence, bundle, tier }: rec {
    inherit name licence bundle tier;
    onnx = convert name file;
    file =
      if hash == null then
        throw "weights: ${name}.mar has no pinned hash yet; prefetch it and fill it in nix/weights/default.nix"
      else
        pkgs.fetchurl { name = "${name}.mar"; inherit url hash; };
  };
in
{
  # SCScore's weights ship inside its own module repository, so the flake
  # input is the pin: no URL and no hash to keep here. See PLAN.md phase 4 —
  # reading the modules is what turned that phase from six models into two.
  scscore = {
    name = "scscore";
    licence = "MIT (the module's own LICENSE)";
    bundle = true;
    source = "${inputs.scscore}/data/model_1024bool.pickle";
    weights = pkgs.runCommand "scscore-weights" { nativeBuildInputs = [ numpyPython ]; } ''
      python ${./convert_scscore.py} ${inputs.scscore}/data/model_1024bool.pickle $out
    '';
  };

  # fast_filter's weights also ship inside its own module repository, so the
  # flake input is the pin. The reaction corpus is an input too, because the
  # probes are fingerprints of real reactions: a trained filter on made-up
  # fingerprints saturates, and a saturated probe cannot fail.
  fastFilter = {
    name = "fast_filter";
    licence = "MIT (the module's own LICENSE)";
    bundle = true;
    source = "${inputs.fast-filter}/data/models/fast_filter/1";
    weights = pkgs.runCommand "fast-filter-weights" { nativeBuildInputs = [ tensorflowPython ]; } ''
      python ${./convert_fast_filter.py} \
        ${inputs.fast-filter}/data/models/fast_filter/1 \
        ${../../corpus/fast_filter.txt} \
        $out
    '';
  };

  # The v1 condition recommender (`context_recommender`'s `/api/v1` routes,
  # which is what upstream's frontend asks). Its weights are not in the
  # module's repository: `scripts/download_trained_models.sh` fetches this
  # archive. The module's README: "Models are released under the same license
  # as the source code (MIT license)."
  contextRecommender = rec {
    name = "context_recommender";
    licence = "MIT (the module's README: its models are under the source's licence)";
    bundle = true;
    tier = "open";
    file = pkgs.fetchurl {
      name = "context_recommender_v1.tar.gz";
      url = "https://www.dropbox.com/scl/fi/97g21iqzxz4gw4l83xjye/v1.tar.gz?rlkey=orny64sno8kd3cbspgbs53qd0&dl=1";
      hash = "sha256-QJ2L5KlbrHAQIeeZ08SvG2X89+mTsJ0AQCsRT9WUJs4=";
    };
    # As upstream's script unpacks it: a directory `v1`.
    v1 = pkgs.runCommand "context-recommender-v1" { } ''
      mkdir -p $out
      tar xzf ${file} -C $out --strip-components=1
    '';
    weights = pkgs.runCommand "context-recommender-weights" { nativeBuildInputs = [ h5Python ]; } ''
      python ${./convert_context.py} ${v1} ${../../corpus/fast_filter.txt} $out
    '';
  };

  # The WLDN5 forward predictor (`forward_predictor/wldn5`), which is what
  # the gateway's forward controller asks by default. Both of its trained
  # models ship inside its own repository, so the flake input is the pin.
  # The module's README: "Models are released under the same license as the
  # source code (MIT license)."
  forwardWldn5 = {
    name = "forward_wldn5";
    licence = "MIT (the module's README: its models are under the source's licence)";
    bundle = true;
    tier = "open";
    source = inputs.forward-wldn5;
    weights = pkgs.runCommand "forward-wldn5-weights" { nativeBuildInputs = [ tensorflowPython ]; } ''
      python ${./convert_wldn5.py} ${inputs.forward-wldn5} ${../../corpus/forward_wldn5.txt} $out
    '';
  };

  # IBM's RXNMapper (`atom_map/rxnmapper`), which is what upstream's
  # `expand_one` asks for the atoms that change in each precursor. Upstream's
  # service is `pip install rxnmapper==0.3.0` and `RXNMapper()`: the model is
  # inside the wheel, so the wheel's hash is the pin. The wheel's LICENSE is
  # MIT ("Copyright 2020 RXN4Chemistry team"), and so is the module's.
  atomMapRxnmapper = rec {
    name = "atom_map_rxnmapper";
    licence = "MIT (the rxnmapper wheel's LICENSE, which the model ships inside)";
    bundle = true;
    tier = "open";
    wheel = pkgs.fetchurl {
      url = "https://files.pythonhosted.org/packages/c4/89/2942b36d92b394ea9e26812b7e29d261c14a0d8fb91bfc5df3e22eb0ca2e/rxnmapper-0.3.0-py3-none-any.whl";
      hash = "sha256-2uDNJpp87ufIHlmwRQ09mv6D9hQBXRfHycBTgGAuUos=";
    };
    source = pkgs.runCommand "rxnmapper-0.3.0-model" { nativeBuildInputs = [ pkgs.unzip ]; } ''
      unzip -q ${wheel} 'rxnmapper/models/*' 'rxnmapper-0.3.0.dist-info/LICENSE' -d wheel
      mkdir -p $out
      cp wheel/rxnmapper/models/transformers/albert_heads_8_uspto_all_1310k/{config.json,pytorch_model.bin,vocab.txt} $out/
      cp wheel/rxnmapper-0.3.0.dist-info/LICENSE $out/LICENSE
    '';
    weights = pkgs.runCommand "atom-map-rxnmapper-onnx" { nativeBuildInputs = [ convertPython ]; } ''
      python ${./convert_rxnmapper.py} ${source} ${../../corpus/fast_filter.txt} $out
      cp ${source}/LICENSE $out/LICENSE
    '';
  };

  templateRelevance = {
    bkms_metabolic = mar {
      name = "bkms_metabolic";
      url = "https://www.dropbox.com/s/dux2enmspyaxfho/bkms_metabolic.mar?dl=1";
      hash = "sha256-Z/IsCT37im+iSVLCx/HPUn5FwVplV66MIaRGqR6uUdI=";
      licence = "free use (reported)";
      bundle = true;
      tier = "open";
    };
    pistachio_ringbreaker = mar {
      name = "pistachio_ringbreaker";
      url = "https://www.dropbox.com/s/8sfmxbu5ogurjzl/pistachio_ringbreaker.mar?dl=1";
      hash = null;
      licence = "free use (reported)";
      bundle = true;
      tier = "unverified";
    };
    pistachio = mar {
      name = "pistachio";
      url = "https://www.dropbox.com/s/3ql3vkbn4pohfa2/pistachio.mar?dl=1";
      hash = "sha256-neDmftoYo0oxHR+DEa4tkUUD25KQAjLOwe7ut9KKzps=";
      licence = "free use (reported)";
      bundle = true;
      tier = "unverified";
    };
    reaxys = mar {
      name = "reaxys";
      url = "https://www.dropbox.com/s/yry380bd2ik1r4w/reaxys.mar?dl=1";
      hash = "sha256-+wW7IW3yxkg7zMc428DlsXqdbOPE8H9K2Nzaegx6xSY=";
      licence = "CC BY-NC 4.0";
      bundle = false;
      tier = "noncommercial";
    };
    reaxys_biocatalysis = mar {
      name = "reaxys_biocatalysis";
      url = "https://www.dropbox.com/s/d627vnxzwa8t75m/reaxys_biocatalysis.mar?dl=1";
      hash = null;
      licence = "CC BY-NC 4.0";
      bundle = false;
      tier = "noncommercial";
    };
  };
}
