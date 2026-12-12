# Environment and start command for each upstream service, transcribed from
# that repo's Dockerfile_cpu and scripts/serve_cpu_in_docker.sh.
#
# x86_64-linux uses upstream's pins unchanged. Other platforms need the
# substitutions marked `sub`, found in the build spike (PLAN.md, "Measured in
# the build spike"); their output is close to upstream but is not the reference.
{ pkgs, lib, inputs, weights }:
let
  exact = pkgs.stdenv.hostPlatform.system == "x86_64-linux";
  sub = upstream: substitute: if exact then upstream else substitute;

  # conda-forge's rdkit 2021.03 for macOS needs a symbol newer libc++ dropped.
  oldLibcxx = lib.optional (!exact) "libcxx<15";

  forge = packages: { channels = [ "conda-forge" ]; inherit packages; };

  # Template sets served by template relevance on the reference stack.
  # `reaxys` is CC BY-NC 4.0 and upstream's default: it is here to be
  # compared against, which is not distribution (see nix/weights).
  templateSets = [ "bkms_metabolic" "pistachio" "reaxys" ];
  modelStore = pkgs.linkFarm "template-relevance-mars" (map
    (name: { name = "${name}.mar"; path = weights.templateRelevance.${name}.file; })
    templateSets);

  workingSet = [
    "atom_map_rxnmapper"
    "context_recommender"
    "fast_filter"
    "forward_wldn5"
    "retro_template_relevance"
    "scscore"
    "tree_search_expand_one"
    "tree_search_mcts"
    "tree_search_retro_star"
  ];

  # A config for the gateway that enables only the working set and removes
  # its deadlines. It is added next to upstream's configs; no upstream file is
  # edited.
  gatewayConfig = pkgs.writeText "module_config_working_set.py" ''
    import os

    from configs.module_config_full import module_config

    _keep = ${builtins.toJSON workingSet}
    module_config["modules_to_start"] = {
        name: name in _keep for name in module_config["modules_to_start"]
    }
    module_config["global"]["require_frontend"] = False
    module_config["retro_template_relevance"]["deployment"][
        "available_model_names"
    ] = ${builtins.toJSON templateSets}

    # Where one-step expansion comes from. Unset: upstream's own expand_one
    # service, as shipped. Set: anything answering that contract on that URL,
    # which is how the verification flow substitutes a fixed table for the
    # model (verify/askcos_verify/expander.py) and compares two tree searches
    # rather than two models. The gateway already supports this; no upstream
    # file is edited to allow it.
    _expand_one = os.environ.get("EXPAND_ONE_URL", "")
    if _expand_one:
        module_config["tree_search_expand_one"]["deployment"][
            "custom_prediction_url"
        ] = _expand_one

    # No timeouts. Upstream gives each module a deadline tuned for a shared
    # deployment (10 s for a model, 100 s for one expansion, 1200 s for a
    # search), and every caller reads a missed deadline as an empty answer:
    # an expansion that ran long becomes a molecule with no precursors, and
    # the search carries on as if that were chemistry. On the fermenter's VM
    # one expansion in six missed its deadline. What is compared here is what
    # upstream computes, not how fast, so the deadlines go. `None` is what
    # `requests` takes to mean "wait".
    for _module in module_config.values():
        _deployment = _module.get("deployment") if isinstance(_module, dict) else None
        if isinstance(_deployment, dict) and "timeout" in _deployment:
            _deployment["timeout"] = None
  '';

  torchStack = {
    conda = [
      (forge ([ "python=3.8.17" "pip=23.2.1" (sub "rdkit=2020.09.5" "rdkit=2021.03.5") ]
        ++ oldLibcxx))
    ] ++ lib.optionals exact [
      { channels = [ "pytorch" "conda-forge" ]; packages = [ "pytorch==1.12.1" "cpuonly" "mkl=2023.2.0" ]; }
      (forge [ "rdchiral_cpp=1.1.2" ])
    ];
    pip = lib.optional (!exact) [ "torch==1.12.1" "rdchiral==1.1.0" ] ++ [
      [
        "fastapi==0.95.1"
        "hdbscan==0.8.40"
        "networkx==2.5.1"
        "numpy==1.24.4"
        "opennmt-py==1.2.0"
        "pandas==1.5.3"
        "pebble==5.0.3"
        "pillow==10.1.0"
        "protobuf==3.19.0"
        "pydantic==1.10.12"
        "requests==2.31.0"
        "rxnmapper==0.3.0"
        "scikit-learn==1.0.2"
        "scipy==1.10.1"
        "torch-model-archiver==0.3.1"
        "torchserve==0.3.1"
        "tqdm==4.66.1"
        "urllib3==1.26.16"
        "uvicorn==0.21.1"
      ]
    ];
  };

  corePip = [
    "bcrypt==4.3.0"
    "CairoSVG==2.9.1"
    "celery[gevent,amqp,redis]==5.6.2"
    "epam.indigo==1.46.0"
    "fastapi[standard]==0.121.3"
    "fastapi-mcp==0.4.0"
    "hdbscan==0.8.44"
    "mcp==1.25.0"
    "networkx==2.6.3"
    "pandas==2.2.3"
    "passlib[bcrypt]==1.7.4"
    "pillow==12.3.0"
    "prometheus-client==0.26.0"
    "protobuf==3.19.0"
    "pulp==2.6.0"
    "pydantic==2.12.4"
    "pymongo==4.4.1"
    "pytest==7.4.1"
    "python-jose[cryptography]==3.3.0"
    "python-multipart==0.0.20"
    "pyyaml==6.0.1"
    "rdkit==2026.3.6"
    "requests==2.31.0"
    "scikit-learn==1.9.1"
    "scipy==1.18.1"
    "svgutils==0.3.4"
    "tqdm==4.66.1"
    "uvicorn==0.38.0"
  ];
  coreConda = [ (forge [ "python=3.13.15" "pip=26.2.1" "cairo" ]) ];

  gatewayUrl = "http://127.0.0.1:9100";
in
{
  template_relevance = torchStack // {
    src = inputs.template-relevance;
    port = 9410;
    runtimeInputs = [ pkgs.jdk11 ];
    # Even with --foreground, the JVM torchserve starts can outlive the
    # process that launched it, and the next launch then refuses with
    # "TorchServe is already running" and exits straight away — which reads
    # on the board as a module that ran and completed, while the previous
    # instance is still quietly serving the port. Clearing it first makes a
    # relaunch mean what it says.
    #
    # `preLaunch`, not `preStart`: preStart prepares the work tree and is
    # shared with `upstream-python-<module>`, which asks this module's own
    # RDKit a question while the service is running. Stopping torchserve
    # there would kill the service the caller is about to query — which is
    # exactly what it did, the first time this was a preStart.
    preLaunch = ''
      torchserve --stop >/dev/null 2>&1 || true
    '';
    # torchserve kills a worker that takes longer than 120 s to answer, and
    # the handler applies the templates as well as scoring them. Same reason
    # as the gateway's deadlines above: a day, which is to say never.
    preStart = ''
      grep -q '^default_response_timeout=' config.properties \
        || printf '\ndefault_response_timeout=86400\n' >> config.properties
    '';
    stopCmd = "torchserve --stop";
    # An open port is not readiness here. torchserve binds 9410 immediately
    # and only then forks a worker to load the model, so a worker that dies
    # on import leaves a module that answers TCP, reports ready, and returns
    # a non-JSON error to the first real request. Readiness is the management
    # API agreeing that every model has a worker in READY.
    readyExec = lib.concatMapStringsSep " && "
      (name: "curl -sf http://127.0.0.1:9411/models/${name} | grep -q '\"status\": \"READY\"'")
      templateSets;
    start = lib.concatStringsSep " " ([
      "torchserve --start --foreground --ncs"
      "--model-store=${modelStore}"
      "--models"
    ] ++ map (name: "${name}=${name}.mar") templateSets ++ [
      "--ts-config ./config.properties"
    ]);
  };

  rxnmapper = torchStack // {
    src = inputs.rxnmapper;
    port = 9671;
    start = "python rxnmapper_server.py";
  };

  fast_filter = {
    src = inputs.fast-filter;
    port = 9611;
    conda = [ (forge ([ "python=3.9.22" "pip=25.2" (sub "rdkit=2020.09.5" "rdkit=2021.03.5") ] ++ oldLibcxx)) ];
    pip = [
      [
        "fastapi==0.116.1"
        "pillow==11.3.0"
        "prometheus-client==0.22.1"
        "protobuf==3.19.0"
        "pydantic==2.11.7"
        "rdchiral==1.1.0"
        "requests==2.32.5"
        "scikit-learn==1.6.1"
        "scipy==1.13.1"
        (sub "tensorflow-cpu==2.7.4" "tensorflow-macos==2.7.0")
        "urllib3==2.5.0"
        "uvicorn==0.35.0"
        "zipp==3.23.0"
      ]
    ];
    start = "python fast_filter_server.py";
  };

  scscore = {
    src = inputs.scscore;
    port = 9741;
    conda = [ (forge ([ "python=3.8.17" (sub "pip=20.0.2" "pip=23.2.1") (sub "rdkit=2020.09.5" "rdkit=2021.03.5") ] ++ oldLibcxx)) ];
    pip = [
      [
        "fastapi==0.95.1"
        "pillow==10.1.0"
        "protobuf==3.19.0"
        "pydantic==1.10.12"
        "rdchiral==1.1.0"
        "requests==2.31.0"
        "scikit-learn==1.0.2"
        "scipy==1.7.3"
        (sub "tensorflow-cpu==2.7.4" "tensorflow-macos==2.7.0")
        "urllib3==1.26.16"
        "uvicorn==0.21.1"
        "zipp==3.20.2"
      ]
    ];
    start = "python scscore_server.py";
  };

  # The condition recommender, from its Dockerfile: the environment is
  # scscore's, package for package. Its weights are not in its repository;
  # `scripts/download_trained_models.sh` unpacks them where `preStart` links
  # them. Only the v1 model is here: the v2 routes load their own weights
  # when first asked, which nothing here does.
  context_recommender = {
    src = inputs.context-recommender;
    port = 9901;
    conda = [ (forge ([ "python=3.8.17" (sub "pip=20.0.2" "pip=23.2.1") (sub "rdkit=2020.09.5" "rdkit=2021.03.5") ] ++ oldLibcxx)) ];
    pip = [
      [
        "fastapi==0.95.1"
        "pillow==10.1.0"
        "protobuf==3.19.0"
        "pydantic==1.10.12"
        "rdchiral==1.1.0"
        "requests==2.31.0"
        "scikit-learn==1.0.2"
        "scipy==1.7.3"
        (sub "tensorflow-cpu==2.7.4" "tensorflow-macos==2.7.0")
        "urllib3==1.26.16"
        "uvicorn==0.21.1"
        "zipp==3.20.2"
      ]
    ];
    preStart = ''
      mkdir -p app/resources/models/context
      ln -sfn ${weights.contextRecommender.v1} app/resources/models/context/v1
    '';
    start = "uvicorn app.main:app --host 127.0.0.1 --port 9901";
  };

  # The WLDN5 forward predictor, from its Dockerfile: the environment is
  # scscore's and the condition recommender's, package for package. Both of
  # its trained models are in its repository, and it loads both as it
  # starts.
  forward_wldn5 = {
    src = inputs.forward-wldn5;
    port = 9501;
    conda = [ (forge ([ "python=3.8.17" (sub "pip=20.0.2" "pip=23.2.1") (sub "rdkit=2020.09.5" "rdkit=2021.03.5") ] ++ oldLibcxx)) ];
    pip = [
      [
        "fastapi==0.95.1"
        "pillow==10.1.0"
        "protobuf==3.19.0"
        "pydantic==1.10.12"
        "rdchiral==1.1.0"
        "requests==2.31.0"
        "scikit-learn==1.0.2"
        "scipy==1.7.3"
        (sub "tensorflow-cpu==2.7.4" "tensorflow-macos==2.7.0")
        "urllib3==1.26.16"
        "uvicorn==0.21.1"
        "zipp==3.20.2"
      ]
    ];
    start = "python wldn5_server.py --server_ip 127.0.0.1";
  };

  expand_one = {
    src = inputs.expand-one;
    port = 9301;
    conda = [ (forge [ "python=3.8.17" "pip=23.2.1" "rdkit=2022.09.5" ]) ]
      ++ lib.optional exact (forge [ "rdchiral_cpp=1.1.2" ]);
    pip = lib.optional (!exact) [ "rdchiral==1.1.0" ] ++ [
      [
        "fastapi==0.95.1"
        "pillow==10.1.0"
        "protobuf==3.19.0"
        "pydantic==1.10.12"
        "pytest==7.4.1"
        "requests==2.31.0"
        "scipy==1.7.3"
        "tqdm==4.66.1"
        "uvicorn==0.21.1"
      ]
    ];
    env.GATEWAY_URL = gatewayUrl;
    start = "python expand_one_server.py";
  };

  mcts = {
    src = inputs.mcts;
    port = 9311;
    conda = coreConda;
    pip = [ corePip ];
    env.GATEWAY_URL = gatewayUrl;
    start = "python mcts_server.py";
  };

  # The other planner. Its Dockerfile pins the same environment as mcts's,
  # package for package, so this costs no new conda resolution — and
  # `upstream-python-retro_star` then answers `number_of_rings` and
  # `canonicalize_smiles` from the planner's own module, which is where its
  # default value function lives.
  retro_star = {
    src = inputs.retro-star;
    port = 9321;
    conda = coreConda;
    pip = [ corePip ];
    env.GATEWAY_URL = gatewayUrl;
    start = "python retro_star_server.py";
  };

  gateway = {
    src = inputs.askcos2-core;
    port = 9100;
    conda = coreConda;
    pip = [ corePip [ "python-keycloak==3.7.0" "rdchiral==1.1.0" ] ];
    dependsOn = [ "mongo" ];
    preStart = ''
      cp -f ${gatewayConfig} configs/module_config_working_set.py
      chmod u+w configs/module_config_working_set.py
    '';
    env = {
      MODULE_CONFIG_PATH = "configs/module_config_working_set.py";
      MONGO_HOST = "127.0.0.1";
      MONGO_PORT = "27017";
      GATEWAY_URL = gatewayUrl;
      # Upstream's published example key; this stack is local-only.
      OAUTH2_SECRET_KEY = "1d21d866fe6c71df2e2ab948e3d7d6bcf369c3d0f1f99d71570dc48365856c49";
      VITE_ENABLE_CHATBOT = "False";
      VITE_GUEST_LOGIN = "True";
    };
    start = "python app.py";
  };
}
