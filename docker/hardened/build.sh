#!/usr/bin/env bash
# Build the two-service media profile from exact committed source, without starting it.
set -euo pipefail
export DOCKER_BUILDKIT=1 GIT_TERMINAL_PROMPT=0
root="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
head="$(git -C "$root" rev-parse HEAD)"
plugin_commit="4c84ecfa5743199cf4271996daca00cfa302ec85"
resources_commit="f70966208477f0850a901c775747df3327ace7b8"
frontend_sha="88bd86659cde3a97e2f0764e67abcfbdff1f0cbee2dc36432e7f7af0d2496181"
command -v docker >/dev/null
command -v python3 >/dev/null
docker info --format '{{.ServerVersion}}' >/dev/null
git -C "$root" diff --quiet HEAD -- || {
    echo "Use a clean committed MP checkout." >&2
    exit 1
}
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/mp" "$work/plugin" "$work/overlay"
git -C "$root" archive "$head" | tar -xf - -C "$work/mp"
# The reviewed frontend hash is tied to this MP release. Stop on upstream version changes.
grep -Fxq "FRONTEND_VERSION = 'v3.3.3'" "$work/mp/version.py"
git -C "$work/plugin" init -q
git -C "$work/plugin" fetch --depth=1 https://github.com/dsywnwlnbmdzs/MoviePilot-Plugins.git "$plugin_commit"
git -C "$work/plugin" checkout --quiet --detach FETCH_HEAD
test "$(git -C "$work/plugin" rev-parse HEAD)" = "$plugin_commit"
# Ephemeral build container only; it is removed after compiling the plugin UI.
docker run --rm --user "$(id -u):$(id -g)" \
    -e HOME=/tmp -e npm_config_cache=/tmp/npm-cache \
    -v "$work/plugin/frontend/cloudsubscribe:/src" -w /src \
    node:22.16.0-bookworm-slim sh -euc \
    'npx --yes pnpm@10.25.0 install --frozen-lockfile && npx --yes pnpm@10.25.0 build'
python3 "$work/mp/docker/hardened/prepare_bundle.py" \
    --plugin-repo "$work/plugin" --plugin-commit "$plugin_commit" \
    --frontend-dist "$work/plugin/frontend/cloudsubscribe/dist" \
    --output "$work/overlay/bundle"
cp "$work/mp/docker/hardened/Dockerfile" "$work/overlay/Dockerfile"
cp "$work/mp/docker/hardened/verify_build_inputs.py" "$work/overlay/"
docker build -f "$work/mp/docker/Dockerfile" \
    --build-arg MP_LOCAL_MEDIA_BUILD=1 \
    --build-arg MOVIEPILOT_PYTHON_VARIANT=standard \
    --build-arg MOVIEPILOT_RESOURCES_REF="$resources_commit" \
    --build-arg MOVIEPILOT_FRONTEND_SHA256="$frontend_sha" \
    --label "org.opencontainers.image.revision=$head" \
    -t moviepilot-local:base "$work/mp"
docker build --build-arg BASE_IMAGE=moviepilot-local:base \
    --build-arg CLOUDSUBSCRIBE_COMMIT="$plugin_commit" \
    --label "org.opencontainers.image.revision=$head" \
    --label "org.moviepilot.cloudsubscribe.revision=$plugin_commit" \
    -t moviepilot-local:media "$work/overlay"
# A build is not a playback acceptance test. Do not start services automatically.
docker image inspect moviepilot-local:media --format '{{.Id}}' >/dev/null
echo "LOCAL_MEDIA_IMAGE_BUILD=OK"
