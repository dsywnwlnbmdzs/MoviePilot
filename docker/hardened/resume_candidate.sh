# shellcheck shell=bash
ai_overlay_paths=(app/adapters/external/server.py app/adapters/system/plugin/health.py app/adapters/system/plugin/preinstalled.py app/adapters/system/update.py app/agent/llm/catalog.py app/agent/llm/helper.py app/agent/llm/provider.py app/api/endpoints/storage.py app/application/plugin/gateway.py app/runtime/config.py app/runtime/event/contracts.py app/runtime/extensions/plugin/loader.py app/runtime/extensions/plugin/projection.py app/runtime/hardened.py app/runtime/settings.py app/schemas/event.py app/schemas/exports.py app/schemas/types.py app/startup/initializers/modules.py app/startup/initializers/plugins.py)
ai_overlay_hashes() {
    local revision="$1" path digest
    local hashes=()
    for path in "${ai_overlay_paths[@]}"; do
        digest="$(git -C "$root" show "$revision:$path" | sha256sum)" || return 1
        digest="${digest%% *}"
        [[ "$digest" =~ ^[0-9a-f]{64}$ ]] || return 1
        hashes+=("$digest")
    done
    (IFS=:; printf '%s' "${hashes[*]}")
}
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
    local older="$1" newer="$2"
    # Allow only reviewed overlay modules and non-runtime build/test metadata.
    # All other base changes require a full base rebuild.
    runtime_compatible "$older" "$newer" \
        ':(exclude)app/adapters/external/server.py' \
        ':(exclude)app/adapters/system/plugin/health.py' \
        ':(exclude)app/adapters/system/plugin/preinstalled.py' \
        ':(exclude)app/adapters/system/update.py' \
        ':(exclude)app/agent/llm/catalog.py' \
        ':(exclude)app/agent/llm/helper.py' \
        ':(exclude)app/agent/llm/provider.py' \
        ':(exclude)app/api/endpoints/storage.py' \
        ':(exclude)app/application/plugin/gateway.py' \
        ':(exclude)app/runtime/config.py' \
        ':(exclude)app/runtime/event/contracts.py' \
        ':(exclude)app/runtime/extensions/plugin/loader.py' \
        ':(exclude)app/runtime/extensions/plugin/projection.py' \
        ':(exclude)app/runtime/hardened.py' \
        ':(exclude)app/runtime/settings.py' \
        ':(exclude)app/schemas/event.py' \
        ':(exclude)app/schemas/exports.py' \
        ':(exclude)app/schemas/types.py' \
        ':(exclude)app/startup/initializers/modules.py' \
        ':(exclude)app/startup/initializers/plugins.py' \
        ':(exclude).github/workflows/**' \
        ':(exclude)docker/hardened/**' \
        ':(exclude)docs/**' \
        ':(exclude)tests/**' \
        ':(exclude)scripts/benchmark_filter_torrents_rust.py' \
        ':(exclude)scripts/benchmark_metainfo_rust.py'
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
    local expected_ai
    expected_ai="$(ai_overlay_hashes "$head")" || return 1
    docker run --rm --network none --user 1000:1000 \
        --entrypoint /opt/venv/bin/python "$candidate" -c \
        'import hashlib,sys; from pathlib import Path; paths=["app/adapters/external/server.py","app/adapters/system/plugin/health.py","app/adapters/system/plugin/preinstalled.py","app/adapters/system/update.py","app/agent/llm/catalog.py","app/agent/llm/helper.py","app/agent/llm/provider.py","app/api/endpoints/storage.py","app/application/plugin/gateway.py","app/runtime/config.py","app/runtime/event/contracts.py","app/runtime/extensions/plugin/loader.py","app/runtime/extensions/plugin/projection.py","app/runtime/hardened.py","app/runtime/settings.py","app/schemas/event.py","app/schemas/exports.py","app/schemas/types.py","app/startup/initializers/modules.py","app/startup/initializers/plugins.py"]; hashes=sys.argv[1].split(":"); assert len(hashes)==len(paths); files=[Path("/app")/p for p in paths]; raws=[p.read_bytes() for p in files]; assert all(p.is_file() and not p.is_symlink() for p in files); assert [hashlib.sha256(raw).hexdigest() for raw in raws]==hashes; [compile(raw,str(p),"exec") for p,raw in zip(files,raws)]' "$expected_ai" || return 1
    echo 'MP_AI_OVERLAY=VERIFIED'
    echo 'MP_FILEMANAGER_OVERLAY=VERIFIED'
    # Run every check as the existing non-root, network-disabled candidate.
    # The exact old test may be fixed in memory, without altering the image.
    # Use the isolated HOME tmpfs for temporary SQLite fixtures instead of
    # consuming Docker overlay space. Do not write bytecode into the image.
    docker run --rm -i --network none --user 1000:1000 \
        --tmpfs /moviepilot:rw,nosuid,nodev,uid=1000,gid=1000,mode=0700,size=64m \
        -e HOME=/moviepilot -e TMPDIR=/moviepilot -e PYTHONDONTWRITEBYTECODE=1 \
        --entrypoint /opt/venv/bin/python "$candidate" - <<'PY'
import hashlib
import os
import runpy
import tempfile
from pathlib import Path

assert os.geteuid() == 1000
assert os.access(Path.home(), os.W_OK | os.X_OK)
assert tempfile.gettempdir() == "/moviepilot", "Offline smoke tmpfs unavailable"
print("OFFLINE_SMOKE_TMPFS=OK", flush=True)
compat = runpy.run_path("/opt/venv/mp_python_compat.py")
compat["verify"]()
import httpx, uvicorn, starlette, websocket, websockets, requests, p115client
from app.runtime.hardened import enabled
assert enabled()
assert os.access(os.environ["CLOAKBROWSER_BINARY_PATH"], os.X_OK)
root = Path("/opt/moviepilot-plugins/plugins.v2/cloudsubscribe")
assert (root / "dist/assets/remoteEntry.js").is_file()
for p in root.rglob("*.py"):
    compile(p.read_bytes(), str(p), "exec")

path = root / "vendor/embyreverseproxy/selftest.py"
raw = path.read_bytes()
if hashlib.sha256(raw).hexdigest() == "392ee91c8fbdb01f65446255c3ec739d3a42f88392e0f76bcc0ed5afc873e00a":
    old = b'''                    launch = await client.get(entry["Url"])
                    assert launch.status_code == 302'''
    new = b'''                    # AsyncClient constructs a next_request even when redirects
                    # are disabled, which rejects opaque intent:/ddplay: URIs.
                    # Exercise the real ASGI route without HTTP URL parsing
                    # of the player's custom protocol, and verify its exact Location.
                    from urllib.parse import quote
                    async with httpx.ASGITransport(app=app) as transport:
                        launch = await transport.handle_async_request(httpx.Request("GET", entry["Url"]))
                        try:
                            assert launch.status_code == 302
                            assert launch.headers["location"] == quote(decoded, safe=":/%#?=@[]!$&'()*+,;")
                        finally:
                            await launch.aclose()'''
    assert raw.count(old) == 1
    fixed = raw.replace(old, new)
    assert hashlib.sha256(fixed).hexdigest() == "b7a71ddda5a9832e386e0f7b4d0b52512ea4aef942632607ebb77bcd28090fff"
    print("DDSREM_LEGACY_SMOKE_PATCH=VERIFIED", flush=True)
    exec(compile(fixed, str(path), "exec"), {"__name__": "__main__", "__file__": str(path)})
else:
    runpy.run_path(str(path), run_name="__main__")
PY
}
