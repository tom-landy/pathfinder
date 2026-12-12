#!/bin/sh
# Copy the region pack the pipeline built into the app, where Xcode bundles it.
# The pack is ignored by git (it ships as a release asset), so run this after each pipeline build.
#   pipeline: python build.py --region east-sussex
#   then:     app/scripts/install-pack.sh [path/to/east-sussex.sqlite]
set -eu
here=$(cd "$(dirname "$0")" && pwd)
src=${1:-$here/../../pipeline/out/east-sussex.sqlite}
dest=$here/../Pathfinder/Packs
if [ ! -f "$src" ]; then
  echo "No pack at $src. Build it first: cd pipeline && .venv/bin/python build.py --region east-sussex" >&2
  exit 1
fi
mkdir -p "$dest"
cp "$src" "$dest/east-sussex.sqlite"
echo "Installed $(du -h "$dest/east-sussex.sqlite" | cut -f1) pack into app/Pathfinder/Packs/"
