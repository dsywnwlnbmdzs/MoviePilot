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

prepare_space() {
    local data available
    data="$(docker info --format '{{.DockerRootDir}}')"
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
