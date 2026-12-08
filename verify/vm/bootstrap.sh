#!/usr/bin/env bash
# Runs ON THE VM, after the client pushed this checkout to ~/ferment/src.
# Builds what the VM needs from verify/flake.nix, then (re)starts two units:
#
#   askcos-agent    the workload agent: the btrfs volume, and process-compose
#   askcos-server   the fermenter's server, which clients talk to
#
# Idempotent: run it again after a `fermenter deploy`.
set -euo pipefail

ROOT="$HOME/ferment"
REPO="$ROOT/src/askcos2_amnesic"
VERIFY="$REPO/verify"
STATE="$ROOT/state"
ASKCOS_STATE="$ROOT/askcos"
SERVER_PORT=8400
AGENT_PORT=8402

NIX=(nix --extra-experimental-features "nix-command flakes" --option flake-registry "")

# The cache the VM host keeps across fermenters (VMSpec.caches): a signed
# binary cache this VM fetches from first and copies its own closure into, so
# a later fermenter on the same host builds and downloads nothing.
CACHES=/mnt/ferment-cache
NIX_CACHE="$CACHES/nix"
if [[ -d "$NIX_CACHE" ]]; then
  if [[ ! -f "$NIX_CACHE/.signing-key" ]]; then
    "${NIX[@]}" key generate-secret --key-name askcos-verify-cache > "$NIX_CACHE/.signing-key.tmp"
    mv "$NIX_CACHE/.signing-key.tmp" "$NIX_CACHE/.signing-key"
  fi
  "${NIX[@]}" key convert-secret-to-public < "$NIX_CACHE/.signing-key" > "$NIX_CACHE/.signing-key.pub"
  NIX+=(--option extra-substituters "file://$NIX_CACHE"
        --option extra-trusted-public-keys "$(cat "$NIX_CACHE/.signing-key.pub")")
fi

mkdir -p "$STATE"
# After the first deploy this is a link into the btrfs volume, which the
# agent mounts: after a reboot it points nowhere until the agent is up.
[[ -L "$ASKCOS_STATE" ]] || mkdir -p "$ASKCOS_STATE"

# A ferment checkout the client pushed (deploy --ferment-src) wins over the
# flake's pin, for co-developing the two.
FERMENT_SRC="$ROOT/src/ferment"
OVERRIDE=()
if [[ -d "$FERMENT_SRC" ]]; then
  echo "askcos-verify: using the pushed ferment checkout" >&2
  OVERRIDE=(--override-input ferment "path:$FERMENT_SRC")
fi

# In the foreground, so a failure lands in the client's terminal and not only
# in the journal. First run downloads python and ferment's dependencies.
echo "askcos-verify: building the VM's python environment..." >&2
"${NIX[@]}" build "${OVERRIDE[@]+"${OVERRIDE[@]}"}" "path:$VERIFY#serverEnv" \
  --out-link "$ROOT/python" >&2
echo "askcos-verify: building the VM's runtime (process-compose, btrfs-progs)..." >&2
"${NIX[@]}" build "${OVERRIDE[@]+"${OVERRIDE[@]}"}" "path:$VERIFY#vmRuntime" \
  --out-link "$ROOT/runtime" >&2

PYTHON="$ROOT/python/bin/python"
RUNTIME_BIN="$ROOT/runtime/bin"

if [[ -d "$NIX_CACHE" ]]; then
  echo "askcos-verify: saving the closure to the shared nix cache..." >&2
  "${NIX[@]}" copy --to "file://$NIX_CACHE?secret-key=$NIX_CACHE/.signing-key&compression=zstd" \
    "$(readlink -f "$ROOT/python")" "$(readlink -f "$ROOT/runtime")" >&2
fi

unit_command() {  # unit, python module
  printf 'sudo systemd-run --quiet --unit=%q --uid=%q --gid=%q --working-directory=%q ' \
    "$1" "$(id -u)" "$(id -g)" "$REPO"
  printf -- '--setenv=HOME=%q --setenv=FERMENT_STATE=%q --setenv=ASKCOS_AMNESIC_STATE=%q ' \
    "$HOME" "$STATE" "$ASKCOS_STATE"
  printf -- '--setenv=PYTHONPATH=%q --setenv=FERMENT_BTRFS_BIN=%q ' "$VERIFY" "$RUNTIME_BIN"
  # process-compose comes from the runtime; nix and sudo from the system.
  printf -- '--setenv=PATH=%q --property=Restart=on-failure %q -m %q\n' \
    "$RUNTIME_BIN:/run/wrappers/bin:/run/current-system/sw/bin" "$PYTHON" "$2"
}

wait_healthy() {  # what, url, how to see why not, [seconds: 120]
  for _ in $(seq 1 "${4:-120}"); do
    if "$RUNTIME_BIN/curl" -sf -m 2 "$2/health" >/dev/null 2>&1; then
      echo "askcos-verify: $1 up" >&2
      return 0
    fi
    sleep 1
  done
  echo "askcos-verify: $1 did not come up; see: $3" >&2
  return 1
}

# The server stops the workload through the agent, so stop it first.
for unit in askcos-server askcos-agent; do
  sudo systemctl stop "$unit.service" 2>/dev/null || true
  sudo systemctl reset-failed "$unit.service" 2>/dev/null || true
done

eval "$(unit_command askcos-agent askcos_verify.agent)"
wait_healthy agent "http://127.0.0.1:$AGENT_PORT" "journalctl -u askcos-agent"
eval "$(unit_command askcos-server askcos_verify.server)"
wait_healthy server "http://127.0.0.1:$SERVER_PORT" "journalctl -u askcos-server"
