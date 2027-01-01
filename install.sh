#!/usr/bin/env bash
set -euo pipefail

repository="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
target="${1:-$HOME/.codex/skills}"

mkdir -p "$target"

for skill in codex-conversation-renamer codex-project-maintenance; do
  mkdir -p "$target/$skill"
  cp -R "$repository/skills/$skill/." "$target/$skill/"
  find "$target/$skill" -type d -name __pycache__ -prune -exec rm -rf {} +
  printf 'installed %s\n' "$target/$skill"
done
