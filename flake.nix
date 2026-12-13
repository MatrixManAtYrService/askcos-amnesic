{
  description = "askcos2_amnesic: ASKCOS in a browser tab, checked against pinned upstream";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

    # Upstream ASKCOSv2, pinned by flake.lock. Sources only; nothing here is a flake.
    askcos2-core = { url = "git+https://gitlab.com/mlpds_mit/askcosv2/askcos2_core.git"; flake = false; };
    template-relevance = { url = "git+https://gitlab.com/mlpds_mit/askcosv2/retro/template_relevance.git"; flake = false; };
    fast-filter = { url = "git+https://gitlab.com/mlpds_mit/askcosv2/fast_filter.git"; flake = false; };
    scscore = { url = "git+https://gitlab.com/mlpds_mit/askcosv2/scscore.git"; flake = false; };
    context-recommender = { url = "git+https://gitlab.com/mlpds_mit/askcosv2/context_recommender.git"; flake = false; };
    forward-wldn5 = { url = "git+https://gitlab.com/mlpds_mit/askcosv2/forward_predictor/wldn5.git"; flake = false; };
    rxnmapper = { url = "git+https://gitlab.com/mlpds_mit/askcosv2/atom_map/rxnmapper.git"; flake = false; };
    expand-one = { url = "git+https://gitlab.com/mlpds_mit/askcosv2/tree_search/expand_one.git"; flake = false; };
    mcts = { url = "git+https://gitlab.com/mlpds_mit/askcosv2/tree_search/mcts.git"; flake = false; };
    retro-star = { url = "git+https://gitlab.com/mlpds_mit/askcosv2/tree_search/retro_star.git"; flake = false; };
    # rdchiral_cpp (MIT). Upstream services pin 1.1.2 from conda-forge.
    rdchiral-cpp = { url = "git+https://gitlab.com/ljn917/rdchiral_cpp.git"; flake = false; };
    askcos-vue-nginx = { url = "git+https://gitlab.com/mlpds_mit/askcosv2/askcos-vue-nginx.git"; flake = false; };
  };

  outputs = inputs:
    let
      lib = inputs.nixpkgs.lib;
      systems = [ "aarch64-darwin" "x86_64-linux" "aarch64-linux" ];

      forAllSystems = f: lib.genAttrs systems (system:
        let
          pkgs = import inputs.nixpkgs {
            inherit system;
            # mongodb-ce is SSPL. Only the native upstream stack uses it.
            config.allowUnfreePredicate = pkg: builtins.elem (lib.getName pkg) [ "mongodb-ce" ];
          };

          # Named in the frontend's footer. The release label is upstream's own,
          # read from the pinned gateway rather than written here twice.
          buildInfo = {
            askcosVersion =
              let line = lib.findFirst (lib.hasPrefix "VITE_VERSION=") null
                (lib.splitString "\n" (builtins.readFile "${inputs.askcos2-core}/.env.example"));
              in if line == null then "unknown"
                 else lib.removeSuffix "\"" (lib.removePrefix "VITE_VERSION=\"" line);
            upstreamRev = inputs.askcos2-core.rev;
            frontendRev = inputs.askcos-vue-nginx.rev;
            # A build from uncommitted work says so, rather than passing for
            # the commit beneath it.
            amnesicRev = inputs.self.shortRev or inputs.self.dirtyShortRev or "unknown";
            amnesicUrl = null;
          };

          upstream = import ./nix/upstream { inherit pkgs lib inputs; };
          weights = import ./nix/weights { inherit pkgs inputs; };
          chem = import ./nix/chem {
            inherit pkgs lib;
            rdchiralSrc = inputs.rdchiral-cpp;
            forwardWeights = weights.forwardWldn5.weights;
          };
          modules = import ./nix/modules {
            inherit pkgs lib;
            scscoreWeights = weights.scscore.weights;
            fastFilterWeights = weights.fastFilter.weights;
            contextWeights = weights.contextRecommender.weights;
            forwardWeights = weights.forwardWldn5.weights;
            mapperWeights = weights.atomMapRxnmapper.weights;
          };
          harness = import ./nix/checks {
            inherit pkgs lib inputs chem weights upstream;
            modulesWasm = modules.wasm;
          };
          data = import ./nix/data {
            inherit pkgs lib weights;
            pricerFixture = pricerRun.fixture;
          };
          browser = import ./nix/browser {
            inherit pkgs lib chem weights duckdb ort data;
            modulesWasm = modules.wasm;
            # The page serves the same SQL and the same fixture the node arm
            # reads, rather than a second copy of either.
            pricerFiles = pricerRun.runner;
            pricerFixture = pricerRun.fixture;
          };
          scscoreRun = import ./nix/scscore {
            inherit pkgs lib chem weights;
            modulesWasm = modules.wasm;
          };
          fastFilterRun = import ./nix/fast_filter {
            inherit pkgs lib chem weights;
            modulesWasm = modules.wasm;
          };
          contextRun = import ./nix/context_recommender {
            inherit pkgs lib chem weights;
            modulesWasm = modules.wasm;
          };
          forwardRun = import ./nix/forward_wldn5 {
            inherit pkgs lib chem weights;
            modulesWasm = modules.wasm;
          };
          mapperRun = import ./nix/atom_map_rxnmapper {
            inherit pkgs lib chem weights ort;
            modulesWasm = modules.wasm;
          };
          expandOneRun = import ./nix/expand_one {
            inherit pkgs lib;
            modulesWasm = modules.wasm;
          };
          mctsRun = import ./nix/mcts {
            inherit pkgs lib;
            modulesWasm = modules.wasm;
          };
          retroStarRun = import ./nix/retro_star {
            inherit pkgs lib;
            modulesWasm = modules.wasm;
          };
          duckdb = import ./nix/duckdb { inherit pkgs lib; };
          ort = import ./nix/ort { inherit pkgs; };
          liveRun = import ./nix/live {
            inherit pkgs lib chem weights duckdb ort;
            inherit (data) precedentFiles;
            modulesWasm = modules.wasm;
            pricerFiles = pricerRun.runner;
            pricerFixture = pricerRun.fixture;
          };
          pricerRun = import ./nix/pricer {
            inherit pkgs lib duckdb;
            modulesWasm = modules.wasm;
          };
          frontend = import ./nix/frontend {
            inherit pkgs lib;
            src = inputs.askcos-vue-nginx;
            core = inputs.askcos2-core;
            inherit buildInfo;
            runtimePage = browser.page;
            dataOf = data.of;
            layData = data.lay;
            layCatalogueOf = data.layCatalogue;
            mirrorData = data.mirror;
            resourceData = data.resource;
            inherit (data) allSets allCatalogues allPrecedents allModules;
            serveScript = ./nix/browser/serve.mjs;
            inherit (browser) driver runsBrowser;
          };
        in
        f {
          inherit system pkgs upstream weights chem modules harness browser data scscoreRun fastFilterRun contextRun forwardRun mapperRun
            expandOneRun mctsRun retroStarRun duckdb pricerRun liveRun frontend;
        });
    in
    {
      packages = forAllSystems ({ upstream, weights, chem, modules, browser, scscoreRun, fastFilterRun, contextRun, forwardRun, mapperRun
        , expandOneRun, mctsRun, retroStarRun, duckdb, pricerRun, liveRun, frontend, ... }:
        upstream.packages // frontend.packages // {
          default = upstream.packages.upstream-stack;

          # Phase 1: the chemistry module and the first ported module.
          inherit chem;
          rdkit-wasm = chem.rdkit;
          chem-gateway = chem.gateway;
        } // lib.concatMapAttrs
          (version: drv:
            let tag = lib.replaceStrings [ "." ] [ "_" ] version; in
            {
              "chem-${tag}" = drv;
              "rdkit-wasm-${tag}" = drv.rdkit;
            })
          chem.variants // {
          modules = modules.native;
          modules-wasm = modules.wasm;

          # Weights converted for the browser, by model name.
          template-relevance-bkms = weights.templateRelevance.bkms_metabolic.onnx;
          template-relevance-pistachio = weights.templateRelevance.pistachio.onnx;
          template-relevance-reaxys = weights.templateRelevance.reaxys.onnx;
          scscore-weights = weights.scscore.weights;
          fast-filter-weights = weights.fastFilter.weights;
          scscore-run = scscoreRun;
          fast-filter-run = fastFilterRun;
          context-recommender-weights = weights.contextRecommender.weights;
          context-recommender-run = contextRun;
          forward-wldn5-weights = weights.forwardWldn5.weights;
          forward-wldn5-run = forwardRun;
          forward-wldn5-run-pinned = forwardRun.runPinned;
          forward-chem = chem.forward;
          # The atom mapper: RXNMapper's graph, its chemistry, and a run.
          atom-map-rxnmapper-weights = weights.atomMapRxnmapper.weights;
          atom-map-rxnmapper-run = mapperRun;
          atom-map-rxnmapper-run-pinned = mapperRun.runPinned;
          mapper-chem = chem.mapper;
          forward-chem-nixpkgs = chem.forwardVariants."2025.03.6";
          expand-one-run = expandOneRun.run;
          expand-one-smoke = expandOneRun.check;
          mcts-run = mctsRun.run;
          mcts-smoke = mctsRun.check;
          retro-star-run = retroStarRun.run;
          retro-star-smoke = retroStarRun.check;
          pricer-run = pricerRun.run;
          pricer-smoke = pricerRun.check;
          duckdb-wasm-node = duckdb.node;
          duckdb-wasm-browser = duckdb.browser;
          pricer-fixture = pricerRun.fixture;
          live-expand-run = liveRun.expand;
          live-search-run = liveRun.search;
          live-world-run = liveRun.world;
          live-gateway-ask = liveRun.ask;
          live-expand-smoke = liveRun.check;
          live-gateway-check = liveRun.gatewayCheck;
          state-replay = liveRun.replay;
        } // browser.packages);

      apps = forAllSystems ({ system, harness, browser, frontend, ... }:
        let
          self = inputs.self.packages.${system};
          named = name: { type = "app"; program = "${self.${name}}/bin/${name}"; };
        in
        {
          default = named "upstream-stack";
          upstream-stack = named "upstream-stack";
          upstream-smoke = named "upstream-smoke";
        } // lib.mapAttrs
          (name: drv: { type = "app"; program = "${drv}/bin/${name}"; })
          (harness.apps // browser.apps // frontend.apps));

      checks = forAllSystems ({ harness, modules, chem, pricerRun, expandOneRun, mctsRun, retroStarRun, liveRun, data, contextRun, forwardRun, mapperRun, ... }:
        harness.checks // {
          # The condition recommender under wasm with the models' chemistry:
          # its probes answered, and both routes answering a reaction.
          context-recommender-smoke = contextRun.check;
          forward-wldn5-smoke = forwardRun.check;
          # The atom mapper, whole, against upstream's own interpreters'
          # recording of the corpus: every line the same.
          atom-map-rxnmapper-smoke = mapperRun.check;
          # Data by hash: a host serving other bytes is refused by name, and
          # what was fetched once is not asked for again.
          data-check = data.check;
          modules = modules.native;
          # The chemistry module's outcome order is libstdc++'s, which is
          # upstream's: held to the real table under GCC.
          gnu-order = chem.orderCheck;
          # Builds the runner and runs it over a fixture catalogue.
          pricer-smoke = pricerRun.check;
          # The same for the expansion runner, over a fixture recording: the
          # one shape two languages have to agree on by hand.
          expand-one-smoke = expandOneRun.check;
          # The expansion with nothing recorded: the port's own chemistry,
          # models and catalogue, and its recording replayed back.
          live-expand-smoke = liveRun.check;
          # The page's half of the runtime: the queue, the dispatcher, the
          # state file and the gateway, and a saved file replayed with the
          # crates alone.
          live-gateway-check = liveRun.gatewayCheck;
          # And for the tree search's, over the same table the comparison runs
          # on: the first case's expected answer is the tree upstream itself
          # produced from it in run 36.
          mcts-smoke = mctsRun.check;
          # And for the Retro* planner's, over the same table: five
          # expansions where MCTS needs three, because every occurrence of a
          # chemical is its own node.
          retro-star-smoke = retroStarRun.check;
        });

      # The written contract per module, so other tooling can read it.
      interfaces = {
        retro_template_relevance = lib.importJSON ./interfaces/retro_template_relevance.json;
      };

      devShells = forAllSystems ({ pkgs, ... }: {
        default = pkgs.mkShell {
          name = "askcos2-amnesic";
          packages = [
            pkgs.cargo
            pkgs.rustc
            pkgs.rustfmt
            pkgs.clippy
            pkgs.nodejs
            pkgs.emscripten
            pkgs.wasm-bindgen-cli
            pkgs.process-compose
          ];
        };
      });
    };
}
