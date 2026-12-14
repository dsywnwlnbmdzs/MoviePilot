# shellcheck shell=bash
# Only these host-side files may change without changing image runtime inputs.
runtime_compatible() {
    local older="$1" newer="$2"
    shift 2
    [[ "$older" =~ ^[0-9a-f]{40}$ && "$newer" =~ ^[0-9a-f]{40}$ ]] &&
        git -C "$root" merge-base --is-ancestor "$older" "$newer" &&
        git -C "$root" diff --quiet "$older" "$newer" -- . \
            ':(exclude)docker/hardened/build.sh' \
            ':(exclude)docker/hardened/build_base.sh' \
            ':(exclude)docker/hardened/resume_candidate.sh' \
            ':(exclude)docker/hardened/deployment_check.py' \
            ':(exclude)docker/hardened/lan_binding.py' \
            ':(exclude)docker/hardened/compose.yaml' \
            ':(exclude)docker/hardened/README.md' \
            ':(exclude)docker/hardened/tests/**' "$@"
}

# These files are applied by the reviewed overlay, not inherited unchanged
# from the base image. Candidate-to-candidate checks remain strict.
base_compatible() {
    runtime_compatible "$1" "$2" \
        ':(exclude)app/runtime/extensions/plugin/projection.py' \
        ':(exclude)docker/hardened/Dockerfile'
}

# Reuse an already-built image only when its runtime inputs have not changed.
select_existing_candidate() {
    local image_id revision plugin base_inputs base_revision expected
    image_id="$(docker image inspect --format '{{.Id}}' "$candidate")" || return 1
    if ! [[ "$image_id" =~ ^sha256:[0-9a-f]{64}$ ]]; then
        echo 'Invalid candidate image ID.' >&2
        return 1
    fi
    revision="$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$image_id")" || return 1
    plugin="$(docker image inspect --format '{{index .Config.Labels "org.moviepilot.cloudsubscribe.revision"}}' "$image_id")" || return 1
    base_inputs="$(docker image inspect --format '{{index .Config.Labels "org.moviepilot.base.inputs"}}' "$image_id")" || return 1
    base_revision="${base_inputs#v1:}"
    base_revision="${base_revision%%:*}"
    expected="v1:${base_revision}:${resources_commit}:${frontend_version}:${frontend_sha}:standard:local-media"
    if ! [[ "$revision" =~ ^[0-9a-f]{40}$ && "$base_revision" =~ ^[0-9a-f]{40}$ && "$plugin" = "$plugin_commit" && "$base_inputs" = "$expected" ]]; then
        echo 'Candidate source or dependency pins do not match; rebuild required.' >&2
        return 1
    fi
    if ! base_compatible "$base_revision" "$revision" || ! runtime_compatible "$revision" "$head"; then
        echo 'Candidate runtime inputs changed or source revision is unavailable; rebuild required.' >&2
        return 1
    fi
    candidate="$image_id"
    echo 'CANDIDATE_REUSED=YES'
}

check_candidate_image() {
    # Verify the effective source file even when resuming an older candidate.
    local expected_projection
    expected_projection="$(git -C "$root" show "$head:app/runtime/extensions/plugin/projection.py" | sha256sum)"
    expected_projection="${expected_projection%% *}"
    [[ "$expected_projection" =~ ^[0-9a-f]{64}$ ]] || return 1
    docker run --rm --network none --user 1000:1000 \
        --entrypoint /opt/venv/bin/python "$candidate" -c \
        'import hashlib,sys; from pathlib import Path; p=Path("/app/app/runtime/extensions/plugin/projection.py"); raw=p.read_bytes(); assert hashlib.sha256(raw).hexdigest()==sys.argv[1]; compile(raw,str(p),"exec")' "$expected_projection" || return 1
    echo 'MP_PROJECTION_OVERLAY=VERIFIED'
    # The real entrypoint prepares HOME for the runtime UID. This smoke test
    # bypasses it, so provide an isolated, writable equivalent without chowning
    # image files or granting root to the test process.
    docker run --rm --network none --user 1000:1000 \
        --tmpfs /moviepilot:rw,nosuid,nodev,uid=1000,gid=1000,mode=0700 \
        -e HOME=/moviepilot \
        --entrypoint /opt/venv/bin/python "$candidate" -c \
        'import os; from pathlib import Path; assert os.geteuid() == 1000; assert os.access(Path.home(), os.W_OK | os.X_OK); import httpx, uvicorn, starlette, websocket, websockets, requests, p115client; from app.runtime.hardened import enabled; assert enabled(); assert os.access(os.environ["CLOAKBROWSER_BINARY_PATH"], os.X_OK); root=Path("/opt/moviepilot-plugins/plugins.v2/cloudsubscribe"); assert (root/"dist/assets/remoteEntry.js").is_file(); [compile(p.read_bytes(), str(p), "exec") for p in root.rglob("*.py")]; import runpy; runpy.run_path(str(root/"vendor/embyreverseproxy/selftest.py"), run_name="__main__")'
}
