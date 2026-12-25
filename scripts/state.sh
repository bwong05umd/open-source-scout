#!/usr/bin/env bash
# Stores a folder as the only commit on a "state" branch of the current repository.
#   state.sh pull <folder>   fetch the folder, or start empty if the branch does not exist
#   state.sh push <folder>   replace the branch, unless someone else changed it since the pull
set -euo pipefail

action=${1:?usage: state.sh pull|push <folder>}
folder=${2:?usage: state.sh pull|push <folder>}
branch=${STATE_BRANCH:-state}
ref="refs/heads/$branch"
# The commit the folder is based on. Empty means the branch must not exist yet.
base_file="$(git rev-parse --absolute-git-dir)/scout-state-base"

case "$action" in
  pull)
    # ls-remote fails on network errors, so an outage is never mistaken for a missing branch.
    listing=$(git ls-remote origin "$ref")
    base=${listing%%[[:space:]]*}
    mkdir -p "$folder"
    if [ -n "$base" ]; then
      git fetch --quiet --depth=1 origin "$base"
      git archive "$base" | tar -x -C "$folder"
    fi
    printf '%s' "$base" > "$base_file"
    ;;
  push)
    [ -f "$base_file" ] || { echo "state.sh: run pull first" >&2; exit 1; }
    base=$(cat "$base_file")
    index=$(mktemp -d)
    trap 'rm -rf "$index"' EXIT
    export GIT_INDEX_FILE="$index/index"
    git --work-tree="$folder" add --all --force .
    tree=$(git write-tree)
    if [ -n "$base" ] && [ "$tree" = "$(git rev-parse "$base^{tree}")" ]; then
      echo "State is unchanged."
      exit 0
    fi
    # No parent: each push replaces the last one, so old snapshots do not pile up in history.
    commit=$(git -c user.name=scout -c user.email=scout@users.noreply.github.com \
      commit-tree "$tree" -m "Update state")
    git push --quiet --force-with-lease="$ref:$base" origin "$commit:$ref"
    printf '%s' "$commit" > "$base_file"
    ;;
  *)
    echo "state.sh: unknown action $action" >&2
    exit 1
    ;;
esac
