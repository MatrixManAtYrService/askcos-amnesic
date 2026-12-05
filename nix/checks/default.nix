# The equivalence harness: one set of checks and commands per ported module.
#
# Three things run in a build sandbox, so `nix flake check` covers them:
#
#   compare-<module>   the candidate against the recorded upstream answers
#   negative-<module>  that the comparator rejects deliberate breakage
#   schema-<module>    the written contract against upstream's source
#
# Recording is not among them: it needs the upstream service running, which
# needs a conda environment that cannot be built in the sandbox. So a
# recording is made by hand (`nix run .#golden-<module>`) and committed, and
# the comparison runs against the committed file. The logits are recomputed
# from the pinned ONNX derivation every time, so they are not committed.
#
# To add a module, add an entry to `ported` below. Everything else follows.
{ pkgs, lib, inputs, chem, modulesWasm, weights, upstream }:
let
  # No RDKit: the candidate's chemistry is the WASM module, and the harness
  # has no other use for one. Fingerprints come from there, logits from ONNX.
  pythonEnv = pkgs.python3.withPackages (ps: [ ps.onnxruntime ps.numpy ]);

  ported = {
    retro_template_relevance = rec {
      # Which model's weights and templates the candidate is checked with.
      model = weights.templateRelevance.bkms_metabolic;
      onnx = model.onnx;

      corpus = ../../corpus/template_relevance.txt;
      golden = ../../golden/templ_rel_${model.name}.json;
      interface = ../../interfaces/retro_template_relevance.json;

      # Upstream's own source, and the candidate's, for the schema check.
      upstreamSrc = inputs.template-relevance;
      candidateSrc = ../../modules/template_relevance/src/lib.rs;

      # Where the service listens when the native stack is up.
      serviceUrl = "http://127.0.0.1:9410";

      compareScript = ./compare_templ_rel.mjs;
      benchScript = ./bench_templ_rel.mjs;
      logitsScript = ../golden/logits_templ_rel.py;
      recordScript = ../golden/record_templ_rel.py;

      # Asking upstream's own RDKit what it makes of the corpus needs that
      # module's environment, so the recording runs its interpreter.
      inputsScript = ../golden/upstream_inputs.py;
      upstreamPython =
        "${upstream.packages.upstream-python-template_relevance}/bin/upstream-python-template_relevance";
    };
  };

  # Recompute the corpus logits into the given path, quietly. `out` is a
  # shell word, so a caller can pass a variable reference.
  #
  # Two steps, because the fingerprint belongs to the candidate: the WASM
  # chemistry module says what the network is fed, and only then is the network
  # run over it. See nix/golden/logits_templ_rel.py.
  logitsStep = module: out: ''
    node ${./wasm_inputs.mjs} ${chem} ${module.onnx} ${module.corpus} \
      ${out}.inputs >/dev/null
    python ${module.logitsScript} ${module.onnx} ${out}.inputs ${out} >/dev/null
  '';

  # A derivation that runs a command and keeps its output, failing the build
  # if the command fails.
  checked = name: { buildInputs, script }: pkgs.runCommand name
    {
      nativeBuildInputs = buildInputs;
      # Nothing here should reach the network or the clock.
      __structuredAttrs = false;
    }
    ''
      set -u
      if ! ( ${script} ) > log 2>&1; then
        cat log
        exit 1
      fi
      cat log
      cp log $out
    '';

  compareCheck = name: module: checked "compare-${name}" {
    buildInputs = [ pkgs.nodejs pythonEnv ];
    script = ''
      ${logitsStep module "logits.json"}
      node ${module.compareScript} ${chem} ${modulesWasm} ${module.onnx} \
        ${module.golden} logits.json
    '';
  };

  negativeCheck = name: module: checked "negative-${name}" {
    buildInputs = [ pkgs.nodejs pythonEnv ];
    script = ''
      ${logitsStep module "logits.json"}
      python ${./negative_templ_rel.py} \
        "${compareRunner name module}/bin/compare-${name}" ${module.golden}
    '';
  };

  schemaCheck = name: module: checked "schema-${name}" {
    buildInputs = [ pkgs.python3 ];
    script = ''
      python3 ${./schema_check.py} ${module.interface} \
        ${inputs.askcos2-core} ${module.upstreamSrc} ${module.candidateSrc}
    '';
  };

  # The comparator as a command, so the negative check and the user both drive
  # the same thing. It takes a recording and, optionally, precomputed logits.
  compareRunner = name: module: pkgs.writeShellApplication {
    name = "compare-${name}";
    runtimeInputs = [ pkgs.nodejs pythonEnv pkgs.coreutils ];
    text = ''
      golden="''${1:-${toString module.golden}}"
      if [ ! -f "$golden" ]; then
        echo "no recording at $golden; run 'nix run .#golden-${name}' with the upstream stack up" >&2
        exit 1
      fi
      logits="''${2:-}"
      if [ -z "$logits" ]; then
        work=$(mktemp -d)
        trap 'rm -rf "$work"' EXIT
        logits="$work/logits.json"
        ${logitsStep module ''"$logits"''}
      fi
      exec node ${module.compareScript} ${chem} ${modulesWasm} ${module.onnx} \
        "$golden" "$logits"
    '';
  };

  benchRunner = name: module: pkgs.writeShellApplication {
    name = "bench-${name}";
    runtimeInputs = [ pkgs.nodejs pythonEnv pkgs.coreutils ];
    text = ''
      corpus="''${1:-${toString module.corpus}}"
      work=$(mktemp -d)
      trap 'rm -rf "$work"' EXIT
      node ${./wasm_inputs.mjs} ${chem} ${module.onnx} "$corpus" \
        "$work/inputs.json" >/dev/null
      python ${module.logitsScript} ${module.onnx} "$work/inputs.json" \
        "$work/logits.json" >/dev/null
      exec node ${module.benchScript} ${chem} ${modulesWasm} ${module.onnx} \
        "$work/logits.json"
    '';
  };

  # Record what upstream does: its answers over HTTP, and what its own RDKit
  # made of the corpus first. Needs the upstream stack running.
  recordRunner = name: module: pkgs.writeShellApplication {
    name = "golden-${name}";
    runtimeInputs = [ pythonEnv pkgs.coreutils ];
    text = ''
      out="''${1:-golden/templ_rel_${module.model.name}.json}"
      corpus="''${2:-${toString module.corpus}}"
      mkdir -p "$(dirname "$out")"
      work=$(mktemp -d)
      trap 'rm -rf "$work"' EXIT

      echo "recording the service's answers..." >&2
      python ${module.recordScript} \
        "''${TEMPL_REL_URL:-${module.serviceUrl}}" ${module.model.name} "$corpus" \
        "$work/responses.json"

      echo "recording what upstream's own RDKit makes of the corpus..." >&2
      ${module.upstreamPython} ${module.inputsScript} \
        "$(realpath "$corpus")" "$work/inputs.json"

      python ${../golden/merge_golden.py} \
        "$work/responses.json" "$work/inputs.json" "$out"
    '';
  };

  # The logits for a corpus, as a file, so something other than the
  # comparator can use them. The cumulative-probability cut is a property of
  # the whole distribution — it counts templates that produced nothing — so
  # anything that has to decide whether a template sits at the cut needs
  # these, and that now includes the verification flow's lenses.
  #
  # The argument is either a corpus (one SMILES per line) or an inputs file
  # already holding canonical SMILES and fingerprint bits: a recording's own
  # `upstream_inputs` half is such a file, which is how the cut can be
  # computed over the fingerprint upstream actually used rather than over one
  # recomputed here.
  logitsRunner = name: module: pkgs.writeShellApplication {
    name = "logits-${name}";
    runtimeInputs = [ pkgs.nodejs pythonEnv pkgs.coreutils ];
    text = ''
      if [ $# -lt 1 ]; then
        echo "usage: logits-${name} <out.json> [corpus or inputs.json]" >&2
        exit 2
      fi
      out="$1"
      given="''${2:-${toString module.corpus}}"
      work=$(mktemp -d)
      trap 'rm -rf "$work"' EXIT
      # An inputs file starts with a JSON object; a corpus starts with a
      # SMILES or a comment. Sniffed rather than taken from the extension,
      # because the recording's halves are named by what made them.
      if [ "$(head -c 1 "$given")" = "{" ]; then
        inputs="$given"
      else
        inputs="$work/inputs.json"
        node ${./wasm_inputs.mjs} ${chem} ${module.onnx} "$given" "$inputs" >/dev/null
      fi
      exec python ${module.logitsScript} ${module.onnx} "$inputs" "$out"
    '';
  };

  negativeRunner = name: module: pkgs.writeShellApplication {
    name = "negative-${name}";
    runtimeInputs = [ pkgs.python3 ];
    text = ''
      golden="''${1:-${toString module.golden}}"
      exec python3 ${./negative_templ_rel.py} \
        "${compareRunner name module}/bin/compare-${name}" "$golden"
    '';
  };

  schemaRunner = name: module: pkgs.writeShellApplication {
    name = "schema-${name}";
    runtimeInputs = [ pkgs.python3 ];
    text = ''
      exec python3 ${./schema_check.py} ${module.interface} \
        "''${ASKCOS2_CORE:-${inputs.askcos2-core}}" ${module.upstreamSrc} \
        ${module.candidateSrc}
    '';
  };

  # Compare two recordings of the same corpus: upstream's behaviour before and
  # after a flake bump. Not per module in the same way, but it needs a
  # module's name for its message.
  diffRunner = pkgs.writeShellApplication {
    name = "diff-golden";
    runtimeInputs = [ pkgs.python3 ];
    text = ''
      if [ $# -lt 2 ]; then
        echo "usage: diff-golden <old recording> <new recording>" >&2
        exit 2
      fi
      exec python3 ${../golden/diff_golden.py} "$1" "$2"
    '';
  };

  # Short names where a module has only one: retro_template_relevance is the
  # only ported module, so `templ-rel` reads better than the full name.
  shortName = name: {
    retro_template_relevance = "templ-rel";
  }.${name} or (lib.replaceStrings [ "_" ] [ "-" ] name);

  perModule = f: lib.concatMapAttrs
    (name: module: { ${f.prefix + shortName name} = f.make (shortName name) module; })
    ported;
in
{
  apps = lib.mergeAttrsList [
    (perModule { prefix = "golden-"; make = recordRunner; })
    (perModule { prefix = "compare-"; make = compareRunner; })
    (perModule { prefix = "bench-"; make = benchRunner; })
    (perModule { prefix = "logits-"; make = logitsRunner; })
    (perModule { prefix = "negative-"; make = negativeRunner; })
    (perModule { prefix = "schema-"; make = schemaRunner; })
    { diff-golden = diffRunner; }
  ];

  checks = lib.mergeAttrsList [
    (perModule { prefix = "compare-"; make = compareCheck; })
    (perModule { prefix = "negative-"; make = negativeCheck; })
    (perModule { prefix = "schema-"; make = schemaCheck; })
    {
      # Building these runs their own test phases.
      inherit chem;
      modules-wasm = modulesWasm;
      template-relevance-onnx = ported.retro_template_relevance.onnx;
    }
  ];
}
