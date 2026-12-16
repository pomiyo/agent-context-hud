#!/bin/sh
# Agent Context HUD installer for macOS and Linux.
#
#   From a checkout:   sh install.sh
#   One line:          curl -fsSL https://raw.githubusercontent.com/pomiyo/agent-context-hud/main/install.sh | sh
#
# Options (environment variables):
#   AGENT_CONTEXT_HUD_SOURCE  pip/uv source to install (default: this checkout, else the GitHub repo)
#   AGENT_CONTEXT_HUD_YES=1   answer yes to every question (non-interactive)
set -eu

# A source archive, so installing needs neither git nor a GitHub login.
REPO_URL="agent-context-hud @ https://github.com/pomiyo/agent-context-hud/archive/refs/heads/main.tar.gz"
SRC="${AGENT_CONTEXT_HUD_SOURCE:-}"
if [ -z "$SRC" ]; then
  HERE="$(cd "$(dirname "$0")" 2>/dev/null && pwd || true)"
  if [ -n "$HERE" ] && [ -f "$HERE/pyproject.toml" ] && grep -q agent-context-hud "$HERE/pyproject.toml"; then
    SRC="$HERE"
  else
    SRC="$REPO_URL"
  fi
fi

say() { printf '\033[1m==>\033[0m %s\n' "$*"; }

if ! command -v uv >/dev/null 2>&1; then
  say "Installing uv (Python package manager from astral.sh)"
  curl -LsSf https://astral.sh/uv/install.sh | sh
  PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"; export PATH
fi

# uv's managed Pythons ship with Tk, so the window works without system packages.
say "Installing agent-context-hud from $SRC"
uv tool install --force --reinstall --refresh --python 3.12 "$SRC"

BIN_DIR="$(uv tool dir --bin 2>/dev/null || echo "$HOME/.local/bin")"
HUD="$BIN_DIR/context-hud"
[ -x "$HUD" ] || HUD="context-hud"

if [ "$(uname -s)" = "Linux" ] && ! "$HUD" doctor 2>/dev/null | grep -q "^tkinter: Tk"; then
  echo "Tk could not load. On Debian/Ubuntu: sudo apt install libx11-6 libxext6 libxrender1 libxft2 libxss1" >&2
fi

YES_FLAG=""
[ "${AGENT_CONTEXT_HUD_YES:-0}" = "1" ] && YES_FLAG="--yes"
say "Connecting your agents"
if [ -z "$YES_FLAG" ] && [ -r /dev/tty ] && (exec </dev/tty) 2>/dev/null; then
  "$HUD" setup all </dev/tty
else
  "$HUD" setup all --yes
fi

say "Starting the HUD"
"$HUD" start || true
echo
"$HUD" doctor || true
echo
echo "Done. Commands: context-hud start | stop | status | doctor | setup | uninstall"
case ":$PATH:" in *":$BIN_DIR:"*) ;; *) echo "Add $BIN_DIR to your PATH to use 'context-hud' directly." ;; esac
