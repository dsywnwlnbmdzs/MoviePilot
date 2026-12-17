# shellcheck shell=bash
# The checkout may change for a plugin pin bump. Only MP inputs and plugin
# requirements affect the reusable image. The final image has its own labels.
runtime_fingerprint() {
    {
        git -C "$root" ls-tree -r -z "$head" | python3 -c '
import sys
for row in sys.stdin.buffer.read().split(b"\0"):
    if row and not row.split(b"\t", 1)[1].startswith((b".github/", b"tests/", b"docs/", b"docker/hardened/")):
        sys.stdout.buffer.write(row + b"\0")
' || return 1
        git -C "$root" ls-tree -r -z "$head" -- docker/hardened/{Dockerfile.runtime,build_base.sh,verify_build_inputs.py,patch_python_warnings.py,prepare_browser.py,resume_candidate.sh,runtime_image.sh} || return 1
        printf '%s\n' linux/amd64 "$resources_commit" "$frontend_version" "$frontend_sha"
        sha256sum < "$1"
    } | sha256sum | cut -d' ' -f1
}

build_runtime() {
    docker build --platform linux/amd64 "${build_proxy_args[@]}" \
        -f "$work/mp/docker/hardened/Dockerfile.runtime" \
        --build-arg BASE_IMAGE=moviepilot-local:base --build-arg MP_AI_OVERLAY_SHA256="$ai_sha" \
        --label "org.moviepilot.runtime.key=$runtime_key" \
        --label "org.opencontainers.image.source=https://github.com/dsywnwlnbmdzs/MoviePilot" \
        -t "$runtime_image" "$work/overlay"
}

check_runtime() {
    local data
    data="$(docker image inspect --format '{{.Os}}/{{.Architecture}} {{index .Config.Labels "org.moviepilot.runtime.key"}} {{index .Config.Labels "org.moviepilot.base.inputs"}}' "$runtime_image")" || return 1
    [[ "$data" = "linux/amd64 $runtime_key v1:"*":$resources_commit:$frontend_version:$frontend_sha:standard:local-media" ]]
}

fetch_runtime() {
    if check_runtime 2>/dev/null; then
        echo RUNTIME_CACHE=HIT
    else
        python3 "$root/docker/hardened/registry_pull.py" runtime "$runtime_key"
        check_runtime
    fi
    node_image=moviepilot-local:node-22.16.0-63f353576d0e
}

start_published() {
    local -a compose=(docker compose -f "$compose_file")
    if "${compose[@]}" up -d --no-deps moviepilot &&
       python3 "$root/docker/hardened/deployment_check.py" wait "$compose_file" &&
       python3 "$root/docker/hardened/deployment_check.py" verify-running "$compose_file" "$plugin_commit" "$plugin_version"; then
        return 0
    fi
    if [[ -n "$current_image" && "$current_image" != "$candidate_image" ]]; then
        echo 'STARTUP_FAILED=RESTORING_PREVIOUS_IMAGE' >&2
        docker tag "$current_image" moviepilot-local:media
        "${compose[@]}" up -d --no-deps moviepilot
        python3 "$root/docker/hardened/deployment_check.py" wait "$compose_file"
        echo IMAGE_ROLLBACK=OK
    fi
    return 1
}
