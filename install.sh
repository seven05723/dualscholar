#!/usr/bin/env bash
set -euo pipefail

REPO_URL="${DUALSCHOLAR_REPO:-https://github.com/seven05723/dualscholar.git}"
INSTALL_DIR="${DUALSCHOLAR_HOME:-$HOME/.local/share/dualscholar}"
SCRIPT_DIR=""

if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi

if [ "${1:-}" = "--local" ] || { [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/skills/dualscholar/SKILL.md" ]; }; then
  SOURCE_DIR="$SCRIPT_DIR/skills/dualscholar"
  echo "Using local DualScholar directory: $SOURCE_DIR"
else
  if ! command -v git >/dev/null 2>&1; then
    echo "Error: git is required for remote installation." >&2
    exit 1
  fi
  if [ -d "$INSTALL_DIR/.git" ]; then
    echo "Updating DualScholar in $INSTALL_DIR ..."
    git -C "$INSTALL_DIR" pull --ff-only
  elif [ -e "$INSTALL_DIR" ]; then
    echo "Error: $INSTALL_DIR exists and is not a git repository. Set DUALSCHOLAR_HOME to another path or remove it first." >&2
    exit 1
  else
    echo "Cloning DualScholar to $INSTALL_DIR ..."
    mkdir -p "$(dirname "$INSTALL_DIR")"
    git clone --depth 1 "$REPO_URL" "$INSTALL_DIR"
  fi
  SOURCE_DIR="$INSTALL_DIR/skills/dualscholar"
fi

if [ ! -f "$SOURCE_DIR/SKILL.md" ]; then
  echo "Error: SKILL.md not found at $SOURCE_DIR" >&2
  exit 1
fi

link_skill() {
  local root="$1"
  local target="$root/dualscholar"
  mkdir -p "$root"
  if [ -L "$target" ]; then
    local current
    current="$(readlink "$target")"
    if [ "$current" = "$SOURCE_DIR" ]; then
      echo "Already linked: $target -> $SOURCE_DIR"
      return 0
    fi
    ln -sfn "$SOURCE_DIR" "$target"
    echo "Updated symlink: $target -> $SOURCE_DIR"
  elif [ -e "$target" ]; then
    echo "Skipped existing non-symlink path (not overwritten): $target" >&2
  else
    ln -s "$SOURCE_DIR" "$target"
    echo "Linked: $target -> $SOURCE_DIR"
  fi
}

link_skill "$HOME/.codex/skills"
link_skill "$HOME/.gemini/config/skills"

if command -v python3 >/dev/null 2>&1; then
  VERSION="$(python3 -B "$SOURCE_DIR/scripts/dualscholar.py" --version)"
  echo "Verified: $VERSION"
else
  echo "Warning: python3 not found. DualScholar requires Python 3.9+." >&2
fi

echo ""
echo "DualScholar is ready. Open a new GPT or Gemini chat in Orca and start with:"
echo '  $dualscholar <your task>   or   /dualscholar <your task>'
