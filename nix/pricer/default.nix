# The ported pricer, runnable over a Parquet catalogue.
#
# The first thing in this repository that needs a query engine, so it is also
# where DuckDB-WASM first appears (`nix/duckdb`). What it answers and how that
# is judged is in docs/equivalence/pricer.md; the decision to use DuckDB at all
# for a 5.42 MB exact-match lookup is PLAN.md's phase 3, 2026-12-01.
{ pkgs, lib, modulesWasm, duckdb }:
let
  runner = pkgs.runCommand "pricer-runner" { } ''
    mkdir -p $out
    cp ${./run.mjs} $out/run.mjs
    cp ${./catalogue.mjs} $out/catalogue.mjs
    cp ${./fixture.mjs} $out/fixture.mjs
  '';

  # The fixture catalogue as a file, and the molecules to ask about, so
  # anything that wants a Parquet to read can have one without an engine of its
  # own. The page ships both, which is how the panel answers something before
  # there is a real catalogue to hand.
  fixture = pkgs.runCommand "pricer-fixture"
    {
      nativeBuildInputs = [ pkgs.nodejs ];
    } ''
    export HOME=${duckdb.home}
    mkdir -p $out
    node ${runner}/fixture.mjs ${duckdb.node} $out
  '';

  run = pkgs.writeShellScriptBin "pricer-run" ''
    if [ $# -lt 3 ]; then
      echo "usage: pricer-run <catalogue.parquet> <corpus.txt> <answers.jsonl> [sources]" >&2
      echo "       sources: a comma-separated list, or [] for the empty filter" >&2
      exit 2
    fi
    # Where DuckDB finds the pinned parquet extension, instead of fetching
    # one: see `nix/duckdb`.
    export HOME=${duckdb.home}
    exec ${lib.getExe pkgs.nodejs} ${runner}/run.mjs \
      ${duckdb.node} ${modulesWasm} "$1" "$2" "$3" "''${4:-}"
  '';

  # A fixture catalogue DuckDB writes itself, the real runner over it, and the
  # answers the rules require. Cheap, and it covers the wiring that the
  # crate's own tests cannot: the SQL, the Arrow conversion, and the order the
  # answers come back in.
  check = pkgs.runCommand "pricer-smoke"
    {
      nativeBuildInputs = [ pkgs.nodejs ];
    } ''
    export HOME=${duckdb.home}
    node ${./check.mjs} ${duckdb.node} ${modulesWasm} ${runner} | tee $out
  '';
in
{
  inherit run check runner fixture;
}
