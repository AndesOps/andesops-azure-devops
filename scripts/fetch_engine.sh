#!/usr/bin/env bash
# Get the engine to run the tests, from the commit in engine.txt.
set -euo pipefail

commit=$(cut -d' ' -f1 "$(dirname "$0")/../engine.txt")
engine=$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/andesops.XXXXXX")
git init -q "$engine"
git -C "$engine" fetch -q --depth 1 https://github.com/AndesOps/andesops "$commit"
git -C "$engine" checkout -q --detach FETCH_HEAD
echo "$engine/src"
