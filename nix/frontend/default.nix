# Upstream's frontend, built from its own source at the flake's pin, and the
# page it makes with the runtime behind it.
#
# The build is upstream's (`vite build`) with what is in this directory and
# nothing else: no fork, no copied component. Five changes, each as small as
# it could be made:
#
#   one-fetch.patch   the API client's two `fetch` calls go to the page's own
#                     dispatcher when there is one
#   worker.patch      the frontend's service worker also loads ours, which
#                     hands the page what the browser asks `/api/` for by URL
#   footer.patch      the one component changed, by decision: the footer said
#                     "Created using FastAPI", linked MIT's privacy statement
#                     and named the git checkout vite ran in, none of which is
#                     true of this page. It now names upstream's release and
#                     pin, this build, the framework, and our own statement
#   index.html        three scripts ahead of the frontend's own: what this
#                     build is, the settings a build with one template set
#                     starts from, and the boot
#   the root          four places that name the site's root, made relative,
#                     so the same build serves under a path (`postPatch`)
#
# The scripts themselves are `web/frontend/`, copied into the frontend's
# `public/` so that its build ships and precaches them as its own files.
{ pkgs, lib, src, runtimePage, serveScript, driver, runsBrowser
  # `nix/data`: `dataOf { sets }` is a manifest and its chunks, `layData` the
  # tool that replaces a file in one (`layCatalogueOf` is that for a run's
  # catalogue, as shell), `allSets` every template set there is.
, dataOf, layData, layCatalogueOf, mirrorData, resourceData, allSets, allCatalogues, allPrecedents, allModules
  # What the footer names: upstream's release label and pins, and this
  # repository's revision. Written into the site, not the frontend build, so
  # that a new commit here does not rebuild the frontend.
, buildInfo
  # Upstream's gateway, for the list of modules it can start.
, core }:
let
  frontend = pkgs.buildNpmPackage {
    pname = "askcos-vue";
    version = "upstream-pin";
    src = "${src}/askcos_vue";
    npmDepsHash = "sha256-5wwN7PUCmbOuWTJ2riniyL2uQgQws1sXmKLadBKkqII=";

    patches = [ ./one-fetch.patch ./worker.patch ./footer.patch ];

    postPatch = ''
      # A static host may serve the site under a path (a project's Pages).
      # Upstream's build is already relative (`base: "./"`); these are the
      # places that name the root anyway. The page's `<base>` says where the
      # site is (written when the site is assembled, below), and the router
      # is told the same.
      substituteInPlace src/router/index.js --replace-fail \
        'history: createWebHistory(),' \
        'history: createWebHistory(new URL(document.baseURI).pathname),'
      substituteInPlace src/components/KetcherMin.vue --replace-fail \
        'src="/ketcher/dist/' 'src="ketcher/dist/'
      substituteInPlace src/components/KetcherModal.vue --replace-fail \
        'src="/ketcher/dist/' 'src="ketcher/dist/'
      # Every link the frontend writes as a whole-page address at the host's
      # root, fixed or computed: made relative, so `<base>` places it. Links
      # by the router (`:to=`) already go through its base.
      grep -rlE "href=\"[\`']?/[a-z]" src | xargs sed -i -E \
        -e 's|(:href="[`'"'"'])/([a-z])|\1\2|g' \
        -e 's|( href=")/([a-z])|\1\2|g'
      if grep -rnE "href=\"[\`']?/[a-z]" src; then
        echo "a link still names the host's root" >&2; exit 1
      fi
      grep -q 'href="`network?tab=IPP&target=' src/components/home/Launchpad.vue
      grep -q 'href="results"' src/components/home/Launchpad.vue
      cp ${../../web/frontend/boot.js} public/amnesic-boot.js
      cp ${../../web/frontend/defaults.js} public/amnesic-defaults.js
      cp ${../../web/frontend/sw.js} public/amnesic-sw.js
      # The one thing the frontend asks of another host: Roboto, from Google's
      # font service. The six weights it names are served from the bundle and
      # its loader is given nothing to load.
      mkdir public/fonts
      for weight in Thin Light Regular Medium Bold Black; do
        cp ${pkgs.roboto}/share/fonts/truetype/Roboto-$weight.ttf public/fonts/
      done
      cp ${../../web/frontend/fonts.css} public/amnesic-fonts.css
      printf 'export async function loadFonts() {}\n' > src/plugins/webfontloader.js
      substituteInPlace index.html --replace-fail \
        '<link rel="stylesheet" href="/nprogress.css" />' \
        '<link rel="stylesheet" href="/nprogress.css" />
    <link rel="stylesheet" href="/amnesic-fonts.css" />'
      substituteInPlace index.html --replace-fail \
        '<script src="/nprogress.js"></script>' \
        '<script src="/amnesic-build.js"></script>
    <script src="/amnesic-defaults.js"></script>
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
  # `amnesic-runtime/` the runtime's own files with the data beside them as
  # a manifest and hash-named chunks (`nix/data`). Links and not copies.
  #
  # `siteOf { sets }` is the site with those template sets in its manifest.
  # The page's files that are data (`model/`, `filter/`, `scorer/`, the
  # catalogue) are left out of the runtime's directory: the runtime reads
  # them through the manifest and nothing else may.
  #
  # The site says where it is served in one place, the `<base>` of its
  # index page, which is `/` here. `host` (below) writes another.
  #
  # `amnesic-files.json` lists the runtime's code, the shell and what the
  # frontend's own worker leaves out, with sizes
  # and one hash over all of it: what a page puts in a cache when its
  # visitor approves, so that afterwards it runs with no host to ask, and
  # how it knows the cache is of another build. `frontend` is the bytes the
  # frontend's own service worker fetches for itself.
  listFiles = ''
    list_files() {
      (
        cd "$1"
        # The frontend's worker keeps scripts, styles, pages and pictures
        # and not what else its pages ask for: the icon font, Roboto, the
        # drawer's template library.
        { find -L amnesic-runtime amnesic -type f -not -path 'amnesic-runtime/data/*'
          find -L . -type f \( -name '*.woff2' -o -name '*.sdf' -o -name '*.txt' -o -name '*.json' -o -name '*.webmanifest' -o -path './fonts/*' \) \
            -not -path './amnesic-runtime/*' -not -path './amnesic/*' -not -name 'amnesic-files.json' | sed 's|^\./||'
        } | LC_ALL=C sort > "$TMPDIR/listed"
        rev=$(xargs sha256sum < "$TMPDIR/listed" | sha256sum | cut -c1-16)
        frontend=$(grep -o '{url:"[^"]*"' sw.js | sed 's/{url:"//;s/"//' | while read -r one; do stat -L -c %s "$one" 2>/dev/null || true; done | paste -sd+ - | bc)
        while read -r one; do printf '%s\t%s\n' "$one" "$(stat -L -c %s "$one")"; done < "$TMPDIR/listed" \
          | jq -R -s --arg rev "$rev" --argjson frontend "''${frontend:-0}" \
              '{ rev: $rev, frontend: $frontend, files: [split("\n")[] | select(length > 0) | split("\t") | { path: .[0], size: (.[1] | tonumber) }] }' \
          > amnesic-files.json
      )
    }
  '';
  siteOf = { sets, catalogues ? [ "buyables" ], precedents ? [ ], modules ? allModules }:
    let data = dataOf { inherit sets catalogues precedents modules; }; in
    pkgs.runCommand "askcos-amnesic-site" { nativeBuildInputs = [ pkgs.jq pkgs.bc ]; } ''
      ${listFiles}
      mkdir -p $out
      cp -r ${frontend}/. $out/
      chmod u+w $out $out/index.html
      substituteInPlace $out/index.html \
        --replace-fail '<head>' '<head>
    <base href="/" />' \
        --replace-fail 'src="/amnesic-build.js"' 'src="./amnesic-build.js"'
      # What a static host with no rewrite rules answers a path it does not
      # hold with: the application, which reads the path itself.
      cp $out/index.html $out/404.html
      # GitHub's Pages runs Jekyll over a site without this.
      touch $out/.nojekyll

      mkdir $out/amnesic-runtime
      for one in ${runtimePage}/*; do
        case "$(basename "$one")" in
          model|filter|scorer|catalogue.parquet|manifest.json|data) ;;
          *) ln -s "$one" $out/amnesic-runtime/ ;;
        esac
      done
      ln -s ${data}/manifest.json $out/amnesic-runtime/manifest.json
      mkdir $out/amnesic-runtime/data
      mirror() {
        ${mirrorData data}
      }
      mirror $out/amnesic-runtime/data

      # The shell: a bar over the frontend, and the amnesic view beside it.
      mkdir $out/amnesic
      cp ${../../web/shell/index.html} $out/amnesic/index.html
      cp ${../../web/shell/privacy.html} $out/amnesic/privacy.html
      cp ${buildScript} $out/amnesic-build.js
      cp ${modulesList} $out/amnesic-modules.json
      # ${tooltipsSame}
      list_files $out
    '';
  # BKMS's precedent counts with it, as the node runtime has them
  # (`nix/live`) and upstream's stack on the fermenter is seeded: a search
  # in a tab and one under node are then told the same counts.
  site = siteOf { sets = allSets; precedents = [ "precedents_bkms" ]; };
  # What goes to a public host first: `pistachio` is a gigabyte whose terms
  # are unconfirmed, and stays out until somebody asks for it by a link.
  # Its buyables are the vendors' catalogues upstream's hosted instance
  # answers from, one a vendor, where the site a run drives has six rows and
  # is handed the run's own.
  # Its precedent counts are the corpora of the sets it offers.
  hostedSite = siteOf {
    sets = lib.filter (name: name != "pistachio") allSets;
    catalogues = allCatalogues;
    precedents = lib.filter (name: name != "precedents_pistachio") allPrecedents;
  };

  layCatalogue = layCatalogueOf { manifest = "${site}/amnesic-runtime/manifest.json"; under = "amnesic-runtime/"; };

  # What this build has of each module upstream can start. The names are
  # upstream's, read from its configuration at the pin; what is said of each
  # is `web/shell/modules.json`. The build fails when the two lists differ,
  # so a module upstream adds cannot go unmentioned and one it drops cannot
  # stay listed.
  modulesList = pkgs.runCommand "amnesic-modules.json" { nativeBuildInputs = [ pkgs.python3 ]; } ''
    python3 - ${core}/configs/module_config_full.py ${../../web/shell/modules.json} > $out <<'PY'
    import json, re, sys
    config = open(sys.argv[1]).read()
    block = re.search(r'"modules_to_start":\s*\{(.*?)\}', config, re.S)
    if not block:
        sys.exit("no modules_to_start in upstream's module_config_full.py")
    names = re.findall(r'"(\w+)":\s*(?:True|False)', block.group(1))
    said = json.load(open(sys.argv[2]))
    unsaid = [name for name in names if name not in said]
    gone = [name for name in said if name not in names]
    if unsaid or gone:
        sys.exit(f"web/shell/modules.json: nothing said of {unsaid}; upstream no longer has {gone}")
    json.dump([{"name": name, **said[name]} for name in names], sys.stdout, indent=1)
    PY
  '';

  # The tooltips this build serves are upstream's at the pin, text for text.
  tooltipsSame = pkgs.runCommand "amnesic-tooltips-same" { nativeBuildInputs = [ pkgs.python3 pkgs.nodejs ]; } ''
    node --input-type=module -e '
      const { TOOLTIPS } = await import(process.argv[1]);
      console.log(JSON.stringify(TOOLTIPS));
    ' ${../../web/runtime/tooltips.mjs} > ours.json
    python3 - ${core}/tooltips ours.json <<'PY'
    import glob, json, os, runpy, sys
    theirs = {
        os.path.basename(path)[:-3]: runpy.run_path(path)["content"]
        for path in sorted(glob.glob(os.path.join(sys.argv[1], "*.py")))
        if not os.path.basename(path).startswith(("_", "."))
    }
    ours = json.load(open(sys.argv[2]))
    if ours != theirs:
        differing = sorted(set(ours) ^ set(theirs)) or [name for name in ours if ours[name] != theirs[name]]
        sys.exit(f"web/runtime/tooltips.mjs is not upstream's tooltips/ at the pin: {differing}")
    print(f"{sum(len(one) for one in ours.values())} tooltip(s), upstream's")
    PY
    touch $out
  '';

  buildScript = pkgs.writeText "amnesic-build.js" ''
    globalThis.amnesicBuild = ${builtins.toJSON buildInfo};
  '';

  serve = pkgs.writeShellApplication {
    name = "amnesic-site";
    runtimeInputs = [ pkgs.nodejs ];
    text = ''
      ${layCatalogue}
      # usage: amnesic-site [port] [catalogue.parquet]
      overlay=()
      if [ -n "''${2:-}" ]; then lay_catalogue "$2"; fi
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
      ${layCatalogue}
      if [ $# -lt 1 ]; then
        echo "usage: browser-site <answers.json> [catalogue.parquet] [target.txt] [port] [minutes]" >&2
        echo "       with no catalogue or target, the fixture catalogue and ethyl acetate" >&2
        exit 2
      fi
      overlay=()
      if [ -n "''${2:-}" ]; then lay_catalogue "$2" --overlay; fi
      if [ -n "''${3:-}" ]; then overlay+=(--overlay "drive-target.txt=$3"); fi
      exec node ${driver}/headless.mjs ${lib.getExe pkgs.chromium} ${site} \
        "$1" "''${4:-8096}" --spa \
        --path "/network?tab=IPP#alone" --inject ${./drive.js} \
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
      ${layCatalogue}
      if [ $# -lt 2 ]; then
        echo "usage: browser-session save <answers.json> [catalogue.parquet] [target.txt] [port] [minutes]" >&2
        echo "       browser-session load <answers.json> <session.json> [catalogue.parquet] [port] [minutes]" >&2
        echo "       save leaves the session beside its answers, as <answers.json>.session.json" >&2
        exit 2
      fi
      overlay=()
      case "$1" in
        save)
          if [ -n "''${3:-}" ]; then lay_catalogue "$3" --overlay; fi
          if [ -n "''${4:-}" ]; then overlay+=(--overlay "drive-target.txt=$4"); fi
          call=__driveSave ;;
        load)
          overlay+=(--overlay "session.json=$3")
          if [ -n "''${4:-}" ]; then lay_catalogue "$4" --overlay; fi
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

  # The amnesic view driven through what it is for: the guard on a heavy
  # template set, the planner's settings, a debug recording (left beside the
  # answers as `<answers.json>.recording.json`), a merge, a stale file and
  # forgetting.
  view = pkgs.writeShellApplication {
    name = "browser-view";
    runtimeInputs = [ pkgs.nodejs ];
    text = ''
      ${layCatalogue}
      if [ $# -lt 1 ]; then
        echo "usage: browser-view <answers.json> [catalogue.parquet] [port] [minutes]" >&2
        exit 2
      fi
      overlay=()
      if [ -n "''${2:-}" ]; then lay_catalogue "$2" --overlay; fi
      exec node ${driver}/headless.mjs ${lib.getExe pkgs.chromium} ${site} \
        "$1" "''${3:-8094}" --spa \
        --path "/amnesic/" --inject ${./drive_view.js} \
        --ready __viewReady --call __driveView \
        --run-minutes "''${4:-60}" "''${overlay[@]}"
    '';
  };

  # -- one bundle, on a network -------------------------------------------------
  # Stage 6. `bundle` is the site as plain files, for any static host that
  # can send three headers. `lan-cert`, `lan-serve` and `lan-drive` are one
  # such host and a browser pointed at it from another machine.

  bundle = pkgs.writeShellApplication {
    name = "bundle";
    runtimeInputs = [ pkgs.coreutils ];
    text = ''
      if [ $# -lt 1 ]; then
        echo "usage: bundle <new directory> [catalogue.parquet]" >&2
        exit 2
      fi
      if [ -e "$1" ]; then echo "bundle: $1 exists" >&2; exit 2; fi
      cp -rL ${site} "$1"
      chmod -R u+w "$1"
      if [ -n "''${2:-}" ]; then
        laid=$(mktemp -d)
        ${layData} ${site}/amnesic-runtime/manifest.json "$laid" "catalogue.parquet=$2"
        cp "$laid/manifest.json" "$1/amnesic-runtime/manifest.json"
        ${resourceData} "$laid/manifest.json" "$1/amnesic-runtime/data/manifest.json" ./
        cp "$laid"/chunks/* "$1/amnesic-runtime/data/chunks/"
      fi
      du -sh "$1"
    '';
  };

  # -- a public host ----------------------------------------------------------------
  # The app for one static host and the data for another, as plain files:
  # what goes to a Pages service by a push and to an object store by a copy.
  # `pistachio` is not in either (`hostedSite`).
  host = pkgs.writeShellApplication {
    name = "host-site";
    runtimeInputs = [ pkgs.coreutils pkgs.gnused pkgs.findutils pkgs.gnugrep pkgs.jq pkgs.bc ];
    text = ''
      ${listFiles}
      TMPDIR=$(mktemp -d)
      if [ $# -lt 2 ]; then
        echo "usage: host-site <new app directory> <new data directory> [base path] [data address]" >&2
        echo "       base path: where the app will be served; / unless said, /name/ for a project's Pages" >&2
        echo "       data address: where the data directory will be served, with its trailing slash;" >&2
        echo "       without one the app looks for it at amnesic-runtime/data/ beside itself" >&2
        exit 2
      fi
      for one in "$1" "$2"; do
        if [ -e "$one" ]; then echo "host-site: $one exists" >&2; exit 2; fi
      done
      base="/''${3:-}/"
      base=$(printf '%s' "$base" | sed -E 's|/+|/|g')
      cp -rL ${hostedSite} "$1"
      chmod -R u+w "$1"
      mv "$1/amnesic-runtime/data" "$2"
      for page in index.html 404.html; do
        sed -i "s|<base href=\"/\" />|<base href=\"$base\" />|" "$1/$page"
        grep -q "<base href=\"$base\" />" "$1/$page"
      done
      if [ -n "''${4:-}" ]; then
        ${resourceData} ${hostedSite}/amnesic-runtime/manifest.json "$1/amnesic-runtime/manifest.json" "$4"
      fi
      # The manifest is among what a page keeps, and it has just changed.
      list_files "$1"
      rm -r "$TMPDIR"
      echo "app:  $(du -sh "$1" | cut -f1) in $1, to be served at $base" >&2
      echo "data: $(du -sh "$2" | cut -f1) in $2''${4:+, to be served at $4}" >&2
      echo "largest file: $(find "$1" "$2" -type f -printf '%s %p\n' | sort -n | tail -1)" >&2
    '';
  };

  # The data, copied to a bucket by the S3 interface: Cloudflare's R2 unless
  # RCLONE_S3_PROVIDER says another. What is there under the same name with
  # the same bytes is not sent again, and what was sent is compared
  # afterwards. The keys are read from the environment by rclone and are in
  # no file and no argument.
  deployData = pkgs.writeShellApplication {
    name = "deploy-data";
    runtimeInputs = [ pkgs.rclone pkgs.curl pkgs.coreutils pkgs.findutils pkgs.gnugrep ];
    text = ''
      if [ $# -lt 1 ]; then
        echo "usage: deploy-data <bucket>[/prefix] [public address] [the app's origin]" >&2
        echo "  from the environment: S3_ENDPOINT (R2: https://<account id>.r2.cloudflarestorage.com)," >&2
        echo "  AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY (R2: an API token with Object Read & Write" >&2
        echo "  on this bucket). With a public address, one chunk is then fetched from it as a browser" >&2
        echo "  on the app's origin would fetch it, and hashed." >&2
        exit 2
      fi
      for need in S3_ENDPOINT AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY; do
        if [ -z "''${!need:-}" ]; then echo "deploy-data: $need is not set" >&2; exit 2; fi
      done
      data=${hostedSite}/amnesic-runtime/data
      export RCLONE_S3_PROVIDER="''${RCLONE_S3_PROVIDER:-Cloudflare}"
      export RCLONE_CONFIG=/dev/null RCLONE_S3_ENV_AUTH=true RCLONE_S3_ENDPOINT="$S3_ENDPOINT" RCLONE_S3_NO_CHECK_BUCKET=true
      export RCLONE_S3_REGION="''${RCLONE_S3_REGION:-auto}"
      echo "deploy-data: $(find -L "$data/chunks" -type f | wc -l | tr -d ' ') chunks, $(du -shL "$data" | cut -f1), to $1 at $S3_ENDPOINT" >&2
      rclone copy --copy-links --checksum --transfers 4 --stats-one-line --stats 10s -v "$data" ":s3:$1"
      rclone check --copy-links --one-way "$data" ":s3:$1"
      echo "deploy-data: every chunk is in the bucket with the bytes it is named for" >&2

      if [ -z "''${2:-}" ]; then
        echo "deploy-data: no public address given, so it was not fetched as a browser would" >&2
        exit 0
      fi
      public="''${2%/}/"
      origin="''${3:-https://example.github.io}"
      # The smallest chunk, so the look costs little.
      name=$(find -L "$data/chunks" -type f -printf '%s %f\n' | sort -n | head -1 | cut -d' ' -f2)
      work=$(mktemp -d)
      trap 'rm -r "$work"' EXIT
      if ! curl -fsS -H "Origin: $origin" -D "$work/headers" -o "$work/chunk" "''${public}chunks/$name"; then
        echo "deploy-data: ''${public}chunks/$name could not be fetched: is the bucket public at that address?" >&2
        exit 1
      fi
      got=$(sha256sum "$work/chunk" | cut -d' ' -f1)
      if [ "$got" != "$name" ]; then
        echo "deploy-data: ''${public}chunks/$name served bytes hashing to $got" >&2; exit 1
      fi
      if ! grep -qiE "^access-control-allow-origin: *(\*|$origin)" "$work/headers"; then
        echo "deploy-data: $public answers, with the right bytes, but does not allow a page on $origin to read them." >&2
        echo "  The bucket needs a CORS policy (R2: the bucket's Settings, CORS Policy):" >&2
        echo '  [{ "AllowedOrigins": ["*"], "AllowedMethods": ["GET", "HEAD"], "AllowedHeaders": ["*"], "MaxAgeSeconds": 86400 }]' >&2
        exit 1
      fi
      echo "deploy-data: $public serves a chunk, with the right bytes, to a page on $origin" >&2
    '';
  };

  # The app, as one commit on a branch of its own with everything under
  # `docs/`, which is a folder GitHub's Pages will serve a branch from. The
  # commit has no parent and replaces the branch, so a redeploy does not add
  # 100 MB to anything's history; the working tree and the current branch are
  # not touched, and nothing is pushed.
  deployApp = pkgs.writeShellApplication {
    name = "deploy-app";
    runtimeInputs = [ pkgs.git pkgs.coreutils host ];
    text = ''
      if [ $# -lt 2 ]; then
        echo "usage: deploy-app <data address> <base path> [branch]" >&2
        echo "  data address: where deploy-data's bucket is served, e.g. https://pub-….r2.dev/" >&2
        echo "  base path: /<repository>/ for a project's Pages, / for a domain of its own" >&2
        echo "  branch: pages unless said. Run inside the repository that will be pushed." >&2
        exit 2
      fi
      branch="''${3:-pages}"
      git rev-parse --git-dir > /dev/null
      from=$(git rev-parse --short HEAD)
      work=$(mktemp -d)
      trap 'rm -rf "$work"' EXIT
      mkdir "$work/tree"
      host-site "$work/tree/docs" "$work/data" "$2" "''${1%/}/"
      tree=$(GIT_INDEX_FILE="$work/index" git --work-tree="$work/tree" add -A . &&
             GIT_INDEX_FILE="$work/index" git write-tree)
      commit=$(git commit-tree "$tree" -m "The site, built from $from: data at ''${1%/}/, served under $2")
      git update-ref "refs/heads/$branch" "$commit"
      echo "deploy-app: branch $branch is now $(git rev-parse --short "$commit"), the app under docs/" >&2
      echo "  to publish: git push --force <remote> $branch" >&2
      echo "  then, once: the repository's Settings, Pages: deploy from branch $branch, folder /docs" >&2
    '';
  };

  # Five visits to the site hosted that way, on this machine: see
  # `drive_hosted.js`. The app is under a path and answered as GitHub's Pages
  # answers; the data is on another port, which is another origin. Any
  # chromium will do, so this is not the fermenter's alone: CHROMIUM names
  # one where nixpkgs packages none.
  hosted = pkgs.writeShellApplication {
    name = "browser-hosted";
    runtimeInputs = [ pkgs.nodejs pkgs.jq pkgs.coreutils pkgs.findutils pkgs.gnused host ];
    text = ''
      if [ $# -lt 1 ]; then
        echo "usage: browser-hosted <answers.json> [port] [minutes]" >&2
        echo "       CHROMIUM=<binary> where this machine's nixpkgs has none" >&2
        exit 2
      fi
      chromium=''${CHROMIUM:-${if runsBrowser then lib.getExe pkgs.chromium else ""}}
      if [ -z "$chromium" ]; then echo "browser-hosted: set CHROMIUM to a chromium binary" >&2; exit 2; fi
      out=$1; port=''${2:-8090}; minutes=''${3:-30}
      good="http://127.0.0.1:$((port + 1))/"; altered="http://127.0.0.1:$((port + 2))/"
      work=$(mktemp -d)
      host-site "$work/app" "$work/data" /askcos-amnesic/ "$good"

      # A host that has every chunk but one, and other bytes of the same
      # length under that one's name.
      manifest="$work/app/amnesic-runtime/manifest.json"
      chunk=$(jq -r '.files["model/bkms_metabolic/model.onnx"].chunks[0].sha256' "$manifest")
      head -c "$(jq -r '.files["model/bkms_metabolic/model.onnx"].chunks[0].size' "$manifest")" /dev/zero > "$work/other"
      jq --arg a "$altered" --arg g "$good" '.sources = [$a, $g]' "$manifest" > "$work/both.json"
      jq --arg a "$altered" '.sources = [$a]' "$manifest" > "$work/alone.json"

      servers=()
      serve_data() {
        node ${serveScript} "$work/data" "$1" "$work/kept-$1.json" --cors --unpluggable "''${@:2}" > "$work/data-$1.log" &
        servers+=($!)
        for _ in $(seq 50); do
          if grep -q serving "$work/data-$1.log"; then return; fi
          sleep 0.2
        done
        echo "browser-hosted: the data server on $1 did not start" >&2; exit 1
      }
      stop_data() {
        for one in "''${servers[@]}"; do kill "$one" 2>/dev/null || true; done
        servers=()
      }
      # The work is two copies of the site and a browser profile a visit:
      # gigabytes, and nobody's once this ends.
      trap 'stop_data; chmod -R u+w "$work" 2>/dev/null; rm -rf "''${work:?}"' EXIT
      # visit <out> <browser profile> <hosts to unplug after Run, as JSON> <fragment> [more for the driver]
      visit() {
        { echo "window.__hostedUnplug = $3;"; echo "''${more:-}"; cat ${./drive_hosted.js}; } > "$work/inject.js"
        node ${driver}/headless.mjs "$chromium" "$work/app" "$1" "$port" \
          --prefix /askcos-amnesic/ --pages --facts --unpluggable --profile "$2" \
          --path "/askcos-amnesic/amnesic/$4" --inject "$work/inject.js" \
          --ready __hostedReady --call __driveHosted --run-minutes "$minutes" "''${@:5}"
      }
      app="http://127.0.0.1:$port/"
      # A link that asks for what a guest at askcos.mit.edu starts with.
      guest=$(node --input-type=module -e '
        const { toFragment } = await import(process.argv[1]);
        console.log(toFragment({ sets: ["reaxys"], precedents: ["precedents_reaxys"], start: { set: "reaxys", iterations: null } }));
      ' ${../../amnesic/profile.mjs})

      # A bare visit; once it has run, neither host answers again.
      serve_data $((port + 1))
      visit "$out.first.json" "$work/profile" "[\"$app\", \"$good\"]" ""
      stop_data
      # The same browser again, and the data's host is not there to ask.
      visit "$out.second.json" "$work/profile" "[\"$app\"]" ""

      # The same browser saves its world to a folder: the data it holds, its
      # configuration and its session. The page hands the driver each file,
      # which is laid out here as the folder was.
      more="window.__hostedSave = true;" visit "$out.saves.json" "$work/profile" "[]" ""
      mkdir -p "$work/app/saved-world/chunks"
      for one in "$out.saves.json".folder.*; do
        name=''${one#"$out.saves.json.folder."}
        case "$name" in
          chunks.*) mv "$one" "$work/app/saved-world/chunks/''${name#chunks.}" ;;
          *) mv "$one" "$work/app/saved-world/$name" ;;
        esac
      done
      (cd "$work/app/saved-world" && find . -type f | sed 's|^\./||' | sort | jq -R . | jq -s . > "$work/list.json")
      mv "$work/list.json" "$work/app/saved-world/list.json"
      # Another browser is given that folder on its first screen. The data's
      # host is not there, and the application's goes once it has run.
      more="window.__hostedFolder = \"''${app}askcos-amnesic/saved-world/\";" \
        visit "$out.folder.json" "$work/profile-folder" "[\"$app\"]" ""

      # Another browser, by the link.
      serve_data $((port + 1))
      visit "$out.guest.json" "$work/profile-guest" "[\"$app\", \"$good\"]" "$guest"
      stop_data

      # Another, by a link that leaves all but one vendor unticked.
      one_vendor=$(node --input-type=module -e '
        const { toFragment } = await import(process.argv[1]);
        console.log(toFragment({ sets: ["bkms_metabolic"], catalogues: ["sigma_aldrich"], start: { set: "bkms_metabolic", iterations: 30 } }));
      ' ${../../amnesic/profile.mjs})
      serve_data $((port + 1))
      visit "$out.vendor.json" "$work/profile-vendor" "[\"$app\", \"$good\"]" "$one_vendor"
      stop_data

      # Another, by a link that asks for the condition recommender, the
      # forward predictor and the atom mapper with the rest: fetched on the
      # first screen, and answered from with no host.
      with_conditions=$(node --input-type=module -e '
        const { toFragment } = await import(process.argv[1]);
        console.log(toFragment({ sets: ["bkms_metabolic"], modules: ["atom_map_rxnmapper", "context_recommender", "forward_wldn5"], start: { set: "bkms_metabolic", iterations: 30 } }));
      ' ${../../amnesic/profile.mjs})
      serve_data $((port + 1))
      visit "$out.conditions.json" "$work/profile-conditions" "[\"$app\", \"$good\"]" "$with_conditions"
      stop_data

      serve_data $((port + 1))
      serve_data $((port + 2)) "chunks/$chunk=$work/other"
      visit "$out.altered.json" "$work/profile-altered" "[]" "" --overlay "amnesic-runtime/manifest.json=$work/both.json"
      visit "$out.alone.json" "$work/profile-alone" "[]" "" --overlay "amnesic-runtime/manifest.json=$work/alone.json"
      stop_data

      jq -n --arg chunk "$chunk" --arg good "$good" --arg altered "$altered" --arg guest "$guest" \
        --argjson app "$(du -sb "$work/app" | cut -f1)" --argjson data "$(du -sb "$work/data" | cut -f1)" \
        --slurpfile first "$out.first.json" --slurpfile second "$out.second.json" --slurpfile guest_visit "$out.guest.json" \
        --slurpfile vendor_visit "$out.vendor.json" --slurpfile conditions_visit "$out.conditions.json" \
        --slurpfile saves "$out.saves.json" --slurpfile folder "$out.folder.json" \
        --slurpfile both "$out.altered.json" --slurpfile alone "$out.alone.json" \
        --slurpfile page "$out.first.json.page.json" --slurpfile page2 "$out.second.json.page.json" \
        --slurpfile page3 "$out.folder.json.page.json" \
        --slurpfile files "$work/app/amnesic-files.json" \
        '{ visits: [ "first", "second", "saves", "from_folder", "guest", "one_vendor", "with_conditions", "altered", "alone" ],
           saves: $saves[0], from_folder: $folder[0], good: $good, altered: $altered, chunk: $chunk,
           guest_link: $guest, first: $first[0], second: $second[0], guest: $guest_visit[0], one_vendor: $vendor_visit[0], with_conditions: $conditions_visit[0],
           altered_then_good: $both[0], altered_alone: $alone[0],
           first_page: $page[0], second_page: $page2[0], folder_page: $page3[0],
           code_bytes: ([$files[0].files[].size] | add), frontend_bytes: $files[0].frontend,
           app_bytes: $app, data_bytes: $data }' > "$out"
      echo "browser-hosted: $out" >&2
    '';
  };

  # An authority of this directory's own and one certificate under it, for
  # the names or addresses the page will be opened at. A browser trusts the
  # page once `ca.pem` is in its store; a driver's throwaway profile is told
  # the certificate's key instead (`spki.txt`).
  cert = pkgs.writeShellApplication {
    name = "lan-cert";
    runtimeInputs = [ pkgs.openssl pkgs.coreutils ];
    text = ''
      if [ $# -lt 2 ]; then
        echo "usage: lan-cert <directory> <name or address> [more ...]" >&2
        exit 2
      fi
      dir=$1; shift
      mkdir -p "$dir"
      san=""
      for one in "$@"; do
        if [[ "$one" =~ ^[0-9.]+$ || "$one" == *:* ]]; then kind=IP; else kind=DNS; fi
        san="''${san:+$san,}$kind:$one"
      done
      if [ ! -e "$dir/ca.pem" ]; then
        openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 30 \
          -subj "/CN=askcos amnesic, this directory only" \
          -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign" \
          -keyout "$dir/ca-key.pem" -out "$dir/ca.pem" 2>/dev/null
      fi
      openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes \
        -subj "/CN=$1" -keyout "$dir/key.pem" -out "$dir/cert.csr" 2>/dev/null
      openssl x509 -req -in "$dir/cert.csr" -CA "$dir/ca.pem" -CAkey "$dir/ca-key.pem" \
        -CAcreateserial -days 30 -out "$dir/cert.pem" \
        -extfile <(printf 'subjectAltName=%s\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\n' "$san") 2>/dev/null
      openssl x509 -in "$dir/cert.pem" -pubkey -noout | openssl pkey -pubin -outform der \
        | openssl dgst -sha256 -binary | base64 > "$dir/spki.txt"
      chmod 600 "$dir/ca-key.pem" "$dir/key.pem"
      echo "lan-cert: $dir/cert.pem for $san, valid 30 days; key hash $(cat "$dir/spki.txt")"
    '';
  };

  lanServe = pkgs.writeShellApplication {
    name = "lan-serve";
    runtimeInputs = [ pkgs.nodejs ];
    text = ''
      ${layCatalogue}
      if [ $# -lt 1 ]; then
        echo "usage: lan-serve <directory lan-cert wrote> [port] [catalogue.parquet] [site directory]" >&2
        echo "       HTTPS on every address of this machine, with the isolation headers" >&2
        exit 2
      fi
      overlay=("session.json=$1/kept.json.session.json")
      if [ -n "''${3:-}" ]; then lay_catalogue "$3"; fi
      exec node ${serveScript} "''${4:-${site}}" "''${2:-8443}" "$1/kept.json" --spa --isolate \
        --host 0.0.0.0 --tls "$1/cert.pem" "$1/key.pem" "''${overlay[@]}"
    '';
  };

  # The session driver of stage 5, against a page served from elsewhere and
  # with whatever chromium this machine has: nixpkgs packages none for darwin.
  lanDrive = pkgs.writeShellApplication {
    name = "lan-drive";
    runtimeInputs = [ pkgs.nodejs ];
    text = ''
      if [ $# -lt 5 ]; then
        echo "usage: lan-drive <chromium binary> <https://address:port> <key hash> save|load <answers.json> [minutes]" >&2
        exit 2
      fi
      case "$4" in
        save) call=__driveSave ;;
        load) call=__driveLoad ;;
        *) echo "lan-drive: save or load, not $4" >&2; exit 2 ;;
      esac
      exec node ${driver}/headless.mjs "$1" - "$5" \
        --origin "$2" --trust-spki "$3" \
        --path "/amnesic/" --inject ${./drive_session.js} \
        --ready __shellReady --call "$call" --run-minutes "''${6:-30}"
    '';
  };
  lan = { inherit bundle; lan-cert = cert; lan-serve = lanServe; lan-drive = lanDrive; host-site = host; browser-hosted = hosted; deploy-data = deployData; deploy-app = deployApp; };
in
{
  inherit frontend site hostedSite serve;
  packages = { askcos-frontend = frontend; amnesic-site = site; amnesic-site-serve = serve; } // lan
    // lib.optionalAttrs runsBrowser { browser-site = headless; browser-session = session; browser-view = view; };
  apps = { amnesic-site = serve; } // lan // lib.optionalAttrs runsBrowser { browser-site = headless; browser-session = session; browser-view = view; };
}
