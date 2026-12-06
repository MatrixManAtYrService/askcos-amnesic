# Upstream's frontend, built from its own source at the flake's pin, and the
# page it makes with the runtime behind it.
#
# The build is upstream's (`vite build`) with what is in this directory and
# nothing else: no fork, no copied component. Three changes, each as small as
# it could be made:
#
#   one-fetch.patch   the API client's two `fetch` calls go to the page's own
#                     dispatcher when there is one
#   worker.patch      the frontend's service worker also loads ours, which
#                     hands the page what the browser asks `/api/` for by URL
#   index.html        two scripts ahead of the frontend's own: the settings a
#                     build with one template set starts from, and the boot
#
# The scripts themselves are `web/frontend/`, copied into the frontend's
# `public/` so that its build ships and precaches them as its own files.
{ pkgs, lib, src, runtimePage, serveScript, driver, runsBrowser }:
let
  frontend = pkgs.buildNpmPackage {
    pname = "askcos-vue";
    version = "upstream-pin";
    src = "${src}/askcos_vue";
    npmDepsHash = "sha256-5wwN7PUCmbOuWTJ2riniyL2uQgQws1sXmKLadBKkqII=";

    patches = [ ./one-fetch.patch ./worker.patch ];

    postPatch = ''
      cp ${../../web/frontend/boot.js} public/amnesic-boot.js
      cp ${../../web/frontend/defaults.js} public/amnesic-defaults.js
      cp ${../../web/frontend/sw.js} public/amnesic-sw.js
      substituteInPlace index.html --replace-fail \
        '<script src="/nprogress.js"></script>' \
        '<script src="/amnesic-defaults.js"></script>
    <script src="/amnesic-boot.js"></script>
    <script src="/nprogress.js"></script>'
    '';

    # Cypress is a dev dependency for upstream's own end-to-end tests. Its
    # install step downloads a browser, which a sandbox has no network for
    # and this build has no use for.
    env.CYPRESS_INSTALL_BINARY = "0";
    # `optionalDependencies` names one platform's esbuild; let npm take the
    # one for the platform it is on.
    npmFlags = [ "--include=optional" ];

    installPhase = ''
      runHook preInstall
      cp -r dist $out
      runHook postInstall
    '';
  };

  # The whole site: upstream's frontend at the root, and under
  # `amnesic-runtime/` everything the runtime page serves, laid out as
  # `web/runtime/worker.mjs` fetches it. Links and not copies; the model
  # alone is 160 MB.
  site = pkgs.runCommand "askcos-amnesic-site" { } ''
    mkdir -p $out
    cp -r ${frontend}/. $out/
    chmod u+w $out
    ln -s ${runtimePage} $out/amnesic-runtime
    # The shell: a bar over the frontend, and the amnesic view beside it.
    mkdir $out/amnesic
    cp ${../../web/shell/index.html} $out/amnesic/index.html
  '';

  serve = pkgs.writeShellApplication {
    name = "amnesic-site";
    runtimeInputs = [ pkgs.nodejs ];
    text = ''
      # usage: amnesic-site [port] [catalogue.parquet]
      overlay=()
      if [ -n "''${2:-}" ]; then overlay+=("amnesic-runtime/catalogue.parquet=$2"); fi
      # The server's one door for a driver writes beside this path; nothing
      # a visitor does reaches it.
      kept=$(mktemp -d)/site.json
      exec node ${serveScript} ${site} "''${1:-8096}" "$kept" --spa "''${overlay[@]}"
    '';
  };

  # A search through upstream's Tree Builder in headless chromium: see
  # `drive.js`. chromium is Linux-only in nixpkgs, so this is the fermenter's.
  headless = pkgs.writeShellApplication {
    name = "browser-site";
    runtimeInputs = [ pkgs.nodejs ];
    text = ''
      if [ $# -lt 1 ]; then
        echo "usage: browser-site <answers.json> [catalogue.parquet] [target.txt] [port] [minutes]" >&2
        echo "       with no catalogue or target, the fixture catalogue and ethyl acetate" >&2
        exit 2
      fi
      overlay=()
      if [ -n "''${2:-}" ]; then overlay+=(--overlay "amnesic-runtime/catalogue.parquet=$2"); fi
      if [ -n "''${3:-}" ]; then overlay+=(--overlay "drive-target.txt=$3"); fi
      exec node ${driver}/headless.mjs ${lib.getExe pkgs.chromium} ${site} \
        "$1" "''${4:-8096}" --spa \
        --path "/network?tab=IPP" --inject ${./drive.js} \
        --ready __siteReady --call __driveTreeBuilder \
        --run-minutes "''${5:-60}" "''${overlay[@]}"
    '';
  };

  # Save a session in one browser and load it in the next: see
  # `drive_session.js`. Two runs, with the browser's profile thrown away
  # between them.
  session = pkgs.writeShellApplication {
    name = "browser-session";
    runtimeInputs = [ pkgs.nodejs ];
    text = ''
      if [ $# -lt 2 ]; then
        echo "usage: browser-session save <answers.json> [catalogue.parquet] [target.txt] [port] [minutes]" >&2
        echo "       browser-session load <answers.json> <session.json> [catalogue.parquet] [port] [minutes]" >&2
        echo "       save leaves the session beside its answers, as <answers.json>.session.json" >&2
        exit 2
      fi
      overlay=()
      case "$1" in
        save)
          if [ -n "''${3:-}" ]; then overlay+=(--overlay "amnesic-runtime/catalogue.parquet=$3"); fi
          if [ -n "''${4:-}" ]; then overlay+=(--overlay "drive-target.txt=$4"); fi
          call=__driveSave ;;
        load)
          overlay+=(--overlay "session.json=$3")
          if [ -n "''${4:-}" ]; then overlay+=(--overlay "amnesic-runtime/catalogue.parquet=$4"); fi
          call=__driveLoad ;;
        *) echo "browser-session: save or load, not $1" >&2; exit 2 ;;
      esac
      exec node ${driver}/headless.mjs ${lib.getExe pkgs.chromium} ${site} \
        "$2" "''${5:-8095}" --spa \
        --path "/amnesic/" --inject ${./drive_session.js} \
        --ready __shellReady --call "$call" \
        --run-minutes "''${6:-60}" "''${overlay[@]}"
    '';
  };
in
{
  inherit frontend site serve;
  packages = { askcos-frontend = frontend; amnesic-site = site; amnesic-site-serve = serve; }
    // lib.optionalAttrs runsBrowser { browser-site = headless; browser-session = session; };
  apps = { amnesic-site = serve; } // lib.optionalAttrs runsBrowser { browser-site = headless; browser-session = session; };
}
