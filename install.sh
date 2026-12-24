#!/usr/bin/env bash
# Set up a fresh machine from this repo in one command, with no questions asked.
#
#   ./install.sh              the full setup for this machine
#   ./install.sh zsh tmux     only these make targets
#
# For cloud dev boxes and containers, whose tools clone a dotfiles repo and run
# its install.sh. The Makefile does the work: this installs what make needs, then
# picks the target. Safe to run again.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

default_target() {
  if [ "$(uname)" = Darwin ]; then echo mac
  elif [[ "$(uname -r)" == *[Mm]icrosoft* ]]; then echo wsl
  elif [ -f /etc/arch-release ]; then echo arch
  elif grep -qs 'Raspberry Pi' /proc/device-tree/model; then echo rpi
  elif command -v apt-get >/dev/null; then echo debian
  else
    echo "install.sh: no default for this machine; name a target (see make help)" >&2
    return 1
  fi
}

if [ $# -eq 0 ]; then
  target="$(default_target)"
  set -- "$target"
fi

if command -v apt-get >/dev/null; then
  export DEBIAN_FRONTEND=noninteractive
  missing=()
  for tool in sudo make git curl; do
    command -v "$tool" >/dev/null || missing+=("$tool")
  done
  if [ ${#missing[@]} -gt 0 ]; then
    as_root=()
    [ "$(id -u)" = 0 ] || as_root=(sudo)
    "${as_root[@]}" apt-get update -q
    "${as_root[@]}" apt-get install -yq "${missing[@]}"
  fi
fi

# where the node and npm targets put things, before a new shell picks them up
export PATH="$HOME/.local/bin:$HOME/.n/bin:$HOME/.npm-global/bin:$PATH"

echo "hbz: make $*"
exec make "$@"
