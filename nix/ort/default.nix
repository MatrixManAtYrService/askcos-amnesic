# ONNX Runtime Web, pinned: the inference backend of the tab, and of every
# node arm that claims to stand in for the tab.
#
# Not in nixpkgs, so the published package is taken as it is. 1.24.3 is the
# closest release to the onnxruntime the harness compares against (python
# 1.24.4); the web package has no 1.24.4. One file, because two fetches of the
# same thing in two places is two versions waiting to happen.
{ pkgs }:
let
  version = "1.24.3";
in
pkgs.fetchzip {
  url = "https://registry.npmjs.org/onnxruntime-web/-/onnxruntime-web-${version}.tgz";
  hash = "sha256-rDv6xEn83YRcUgGHs/MiihUFlqvk/WWIbozUJnxYDiU=";
  passthru = { inherit version; };
}
