# shellcheck shell=bash
image_id() {
    docker image inspect --format '{{.Id}}' "$1" 2>/dev/null || true
}

remove_preview() {
    local ref="$1" expected="$2" id
    id="$(image_id "$ref")"
    [[ -n "$id" && "$id" == "$expected"* ]] || return 0
    [[ "$id" != "$(image_id moviepilot-local:media)" && "$id" != "$(image_id moviepilot-local:media-previous)" ]] || return 0
    local containers
    containers="$(docker ps -aq --filter "ancestor=$id")" || return 1
    [[ -z "$containers" ]] || return 0
    docker image rm "$ref" >/dev/null && echo "PREVIEW_REMOVED=${id:7:12}"
}

# Only remove dangling final MP images, never untagged layers from other projects.
remove_unused_media_images() {
    local ids id refs containers removed=0
    ids="$(docker image ls --no-trunc --quiet --filter dangling=true \
        --filter label=org.moviepilot.cloudsubscribe.revision)" || return 1
    while IFS= read -r id; do
        [[ "$id" =~ ^sha256:[0-9a-f]{64}$ ]] || continue
        containers="$(docker ps -aq --filter "ancestor=$id")" || return 1
        [[ -z "$containers" ]] || continue
        # Recheck tags, digests and both build labels immediately before removal.
        refs="$(docker image inspect --format '{{len .RepoTags}} {{len .RepoDigests}} {{index .Config.Labels "org.opencontainers.image.revision"}} {{index .Config.Labels "org.moviepilot.cloudsubscribe.revision"}}' "$id")" || continue
        [[ "$refs" =~ ^0\ 0\ [0-9a-f]{40}\ [0-9a-f]{40}$ ]] || continue
        if docker image rm --no-prune "$id" >/dev/null; then
            echo "OLD_MEDIA_REMOVED=${id:7:12}"
            removed=$((removed + 1))
        else
            echo "OLD_MEDIA_SKIPPED=${id:7:12}" >&2
        fi
    done <<< "$ids"
    echo "OLD_MEDIA_REMOVED_COUNT=$removed"
}

prepare_space() {
    local data available
    data="$(docker info --format '{{.DockerRootDir}}')"
    if [[ ${1:-} == force ]]; then remove_unused_media_images; fi
    remove_preview moviepilot-local:official-candidate sha256:da73a1b8a6c385b6bd2ea3704c5769c13b02017579f4b333940f1b2a91c92633
    remove_preview ghcr.io/jxxghp/moviepilot@sha256:8458b71ee4988569ca0a10c52a0a05bf5d1ab53993d0aca6f2ff47d13362cd70 sha256:a37ff9d22e2c
    available="$(df -BM --output=avail "$data" | tail -1 | tr -dc '0-9')"
    if [[ ${1:-} == force ]] || ((available < 8192)); then
        echo PRUNE_UNUSED_BUILD_CACHE=YES
        docker builder prune -af >/dev/null
        available="$(df -BM --output=avail "$data" | tail -1 | tr -dc '0-9')"
    fi
    echo "DOCKER_FREE_MIB=$available"
    [[ ${1:-} == force ]] || ((available >= 2048)) || { echo 'Insufficient disk for local plugin build.' >&2; return 1; }
}
