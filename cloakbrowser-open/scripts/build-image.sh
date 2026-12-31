#!/usr/bin/env bash
# Patch a CloakBrowser 159 Linux x64 folder with cloakbrowser-open, stage the
# Docker recipe temporarily, build the image, and clean up staged files.
#
# Usage:
#   ./scripts/build-image.sh /path/to/cloakbrowser-linux-x64 [image-tag]
#   DOCKER=podman ./scripts/build-image.sh /path/to/cloakbrowser-linux-x64
set -euo pipefail

CB_DIR="${1:?usage: $0 /path/to/cloakbrowser-linux-x64 [image-tag]}"
TAG="${2:-cloakbrowser-open:159}"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DOCKER="${DOCKER:-docker}"

if [ ! -f "$CB_DIR/chrome" ]; then
    echo "error: $CB_DIR/chrome not found" >&2
    exit 1
fi

PYTHONPATH="$REPO_DIR" python3 -m cloakbrowser_open patch "$CB_DIR/chrome"

staged="Dockerfile docker-entrypoint.sh .dockerignore"
cleanup() {
    for f in $staged; do rm -f "$CB_DIR/$f"; done
}
trap cleanup EXIT

cp "$REPO_DIR/docker/Dockerfile" "$REPO_DIR/docker/docker-entrypoint.sh" \
   "$REPO_DIR/docker/.dockerignore" "$CB_DIR/"

"$DOCKER" build --platform linux/amd64 -t "$TAG" "$CB_DIR"

echo "built $TAG from $CB_DIR"
