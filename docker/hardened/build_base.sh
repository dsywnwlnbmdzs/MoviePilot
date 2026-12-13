# shellcheck shell=bash
# Reuse only a base built by this script from the exact same reviewed inputs.
# Cleanup is opt-in and runs after the base is safely tagged.
build_local_base() {
    local base_key existing
    base_key="v1:${head}:${resources_commit}:${frontend_version}:${frontend_sha}:standard:local-media"
    existing="$(docker image inspect --format '{{index .Config.Labels "org.moviepilot.base.inputs"}}' moviepilot-local:base 2>/dev/null || true)"
    if [ "$existing" = "$base_key" ]; then
        echo 'BASE_IMAGE_CACHE=HIT'
    else
        docker build "${build_proxy_args[@]}" -f "$work/mp/docker/Dockerfile" \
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
