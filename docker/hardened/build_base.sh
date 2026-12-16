# shellcheck shell=bash
# Reuse only a base built by this script from compatible reviewed runtime inputs.
# Cleanup is opt-in and runs after the base is safely tagged.
build_local_base() {
    local base_key existing base_revision
    base_key="v1:${head}:${resources_commit}:${frontend_version}:${frontend_sha}:standard:local-media"
    existing="$(docker image inspect --format '{{index .Config.Labels "org.moviepilot.base.inputs"}}' moviepilot-local:base 2>/dev/null || true)"
    base_revision="${existing#v1:}"
    base_revision="${base_revision%%:*}"
    if [ "$existing" = "$base_key" ] || {
        [[ "$base_revision" =~ ^[0-9a-f]{40}$ && "$existing" = "v1:${base_revision}:${resources_commit}:${frontend_version}:${frontend_sha}:standard:local-media" ]] &&
        runtime_compatible "$base_revision" "$head"
    }; then
        echo 'BASE_IMAGE_CACHE=HIT'
    else
        if [ "${require_cached_base:-false}" = true ]; then
            echo 'Compatible cached base unavailable; refusing full rebuild.' >&2
            return 1
        fi
        docker build --platform linux/amd64 "${build_proxy_args[@]}" -f "$work/mp/docker/Dockerfile" \
            --build-arg MP_LOCAL_MEDIA_BUILD=1 \
            --build-arg MOVIEPILOT_PYTHON_VARIANT=standard \
            --build-arg MOVIEPILOT_RESOURCES_REF="$resources_commit" \
            --build-arg MOVIEPILOT_FRONTEND_SHA256="$frontend_sha" \
            --label "org.opencontainers.image.revision=$head" \
            --label "org.moviepilot.base.inputs=$base_key" \
            -t moviepilot-local:base "$work/mp" || return 1
        echo 'BASE_IMAGE_BUILD=OK'
    fi
    if "$prune_build_cache"; then
        echo 'PRUNE_UNUSED_DOCKER_BUILD_CACHE=YES'
        docker builder prune -af || return 1
        docker image prune -f || return 1
    fi
}
