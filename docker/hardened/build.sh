#!/usr/bin/env bash
# Build the local media image; start only when explicitly requested.
set -euo pipefail
start=false
published=false
make_runtime=false
key_only=false
prune_build_cache=false
resume_candidate=false
require_cached_base=false
for arg in "$@"; do
    case "$arg" in
        --published-base) published=true ;;
        --runtime-key) key_only=true ;;
        --build-runtime) make_runtime=true ;;
        --start) start=true ;;
        --prune-build-cache) prune_build_cache=true ;;
        --resume-candidate) resume_candidate=true ;;
        --require-cached-base) require_cached_base=true ;;
        *) echo "Usage: build.sh [--start] [--published-base | --build-runtime] [--prune-build-cache] [--require-cached-base] [--resume-candidate]" >&2; exit 2 ;;
    esac
done
if { $published || $make_runtime; } && { $resume_candidate || $require_cached_base || $prune_build_cache || { $make_runtime && { $start || $published; }; }; }; then
    echo 'Incompatible runtime options.' >&2
    exit 2
fi
if $resume_candidate && { $prune_build_cache || $require_cached_base; }; then
    echo 'Resume does not need build or cache options.' >&2
    exit 2
fi
if $start && [ "$(id -u)" -ne 0 ]; then
    echo "Run with sudo to create the new media state directories." >&2
    exit 1
fi
export DOCKER_BUILDKIT=1 GIT_TERMINAL_PROMPT=0
root="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
head="$(git -C "$root" rev-parse HEAD)"
plugin_commit="${MP_PLUGIN_COMMIT:-d5bfce7d73560d145cc52693f28d53a83259dad4}"
plugin_version="${MP_PLUGIN_VERSION:-1.7.24}"
resources_commit="${MP_RESOURCES_COMMIT:-f70966208477f0850a901c775747df3327ace7b8}"
frontend_sha="${MP_FRONTEND_SHA256:-25ffc5bbeb087f758be02c01f65a5907d2d8c1cf6e0340454ad039e43952bc51}"
frontend_version="${MP_FRONTEND_VERSION:-v3.3.6}"
compose_file="${MP_DEPLOY_COMPOSE:-$root/docker/hardened/compose.yaml}"
candidate="moviepilot-local:media-candidate"
if ! [[ "$plugin_commit" =~ ^[0-9a-f]{40}$ && "$plugin_version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ && "$resources_commit" =~ ^[0-9a-f]{40}$ && "$frontend_sha" =~ ^[0-9a-f]{64}$ && "$frontend_version" =~ ^v[0-9]+\.[0-9]+\.[0-9]+([-\.][A-Za-z0-9.\-]+)?$ ]]; then
    echo 'Invalid build source pins.' >&2
    exit 1
fi
command -v docker >/dev/null
command -v python3 >/dev/null
command -v curl >/dev/null
docker info --format '{{.ServerVersion}}' >/dev/null
git -C "$root" diff --quiet HEAD -- || {
    echo "Use a clean committed MP checkout." >&2
    exit 1
}
source "$root/docker/hardened/resume_candidate.sh"
# Fail before browser download, frontend compilation or plugin dependency resolution
# if the caller explicitly requires the existing base image.
if $require_cached_base; then
    existing_base="$(docker image inspect --format '{{index .Config.Labels "org.moviepilot.base.inputs"}}' moviepilot-local:base 2>/dev/null || true)"
    base_revision="${existing_base#v1:}"
    base_revision="${base_revision%%:*}"
    if ! [[ "$base_revision" =~ ^[0-9a-f]{40}$ &&
            "$existing_base" = "v1:${base_revision}:${resources_commit}:${frontend_version}:${frontend_sha}:standard:local-media" ]] ||
            ! base_compatible "$base_revision" "$head"; then
        echo 'CACHED_BASE_PREFLIGHT=INCOMPATIBLE (no rebuild attempted)' >&2
        exit 1
    fi
    echo 'CACHED_BASE_PREFLIGHT=OK'
fi
if $resume_candidate; then
    select_existing_candidate
else
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/mp" "$work/plugin" "$work/overlay"
git -C "$root" archive "$head" | tar -xf - -C "$work/mp"
PYTHONDONTWRITEBYTECODE=1 python3 "$work/mp/docker/hardened/tests/test_ai_policy.py"
# Honor caller-supplied proxy variables only during builds; never add them to Compose.
# A single explicit build proxy takes precedence over inherited proxy pairs.
# Never pass its value in a command line, image label, or Compose configuration.
if [[ -n "${MP_BUILD_PROXY:-}" ]]; then
    export http_proxy="$MP_BUILD_PROXY" https_proxy="$MP_BUILD_PROXY"
    unset ALL_PROXY all_proxy MP_BUILD_PROXY
fi
source "$work/mp/docker/hardened/build_proxy.sh"
if [[ -n "${http_proxy:-}${https_proxy:-}${all_proxy:-}" ]]; then
    python3 - <<'PY'
import os
from urllib.parse import urlsplit

for name in ("http_proxy", "https_proxy", "all_proxy"):
    raw = os.environ.get(name)
    if not raw:
        continue
    try:
        url = urlsplit(raw)
        valid = (url.scheme in {"http", "https", "socks", "socks4", "socks4a", "socks5", "socks5h"}
                 and bool(url.hostname) and url.port != 0
                 and url.path in ("", "/") and not url.query and not url.fragment
                 and not any(c.isspace() or ord(c) < 32 or c == "\\" for c in raw))
    except ValueError:
        valid = False
    if not valid:
        raise SystemExit(f"BUILD_PROXY_INVALID={name} (use http://host:port)")
print("BUILD_PROXY_FORMAT=OK")
PY
fi
# The reviewed frontend hash is tied to this MP release. Stop on upstream version changes.
grep -Fxq "FRONTEND_VERSION = '$frontend_version'" "$work/mp/version.py"
# Fail early on host download errors, and retain verified compressed assets.
if ! $published && ! $key_only; then
    python3 "$work/mp/docker/hardened/prepare_browser.py" prefetch "$work/overlay/browser-artifacts"
fi
git -C "$work/plugin" init -q
if [ -n "${MP_PLUGIN_REPO:-}" ]; then
    git -C "$work/plugin" fetch --update-shallow --no-tags "$MP_PLUGIN_REPO" "$plugin_commit"
else
    git -C "$work/plugin" fetch --depth=1 https://github.com/dsywnwlnbmdzs/MoviePilot-Plugins.git "$plugin_commit"
fi
git -C "$work/plugin" checkout --quiet --detach FETCH_HEAD
test "$(git -C "$work/plugin" rev-parse HEAD)" = "$plugin_commit"
if $key_only; then
    source "$root/docker/hardened/runtime_image.sh"
    runtime_fingerprint "$work/plugin/plugins.v2/cloudsubscribe/requirements.txt"
    exit 0
fi
# Run local-only naming and signed-origin migration regressions before any frontend/image build.
if [ -f "$work/plugin/tests/test_hardened_smart_strm.py" ]; then
    PYTHONDONTWRITEBYTECODE=1 python3 "$work/plugin/tests/test_hardened_smart_strm.py"
    PYTHONDONTWRITEBYTECODE=1 python3 "$work/plugin/tests/test_hardened_native_strm_origin.py"
    echo "STRM_NAMING_REGRESSION=OK"
fi
if [[ "$plugin_version" = "1.7.20" || "$plugin_version" = "1.7.21" || "$plugin_version" = "1.7.22" || "$plugin_version" = "1.7.23" || "$plugin_version" = "1.7.24" ]]; then
    PYTHONDONTWRITEBYTECODE=1 python3 "$work/plugin/tests/test_cloud_routing.py"
    PYTHONDONTWRITEBYTECODE=1 python3 "$work/plugin/tests/test_unified_cloudsubscribe.py"
    if [[ "$plugin_version" = "1.7.21" || "$plugin_version" = "1.7.22" || "$plugin_version" = "1.7.23" || "$plugin_version" = "1.7.24" ]]; then
        PYTHONDONTWRITEBYTECODE=1 python3 "$work/plugin/tests/test_filemanager_sync.py"
    fi
fi
if $make_runtime || $published; then
    source "$root/docker/hardened/runtime_image.sh"
    runtime_key="$(runtime_fingerprint "$work/plugin/plugins.v2/cloudsubscribe/requirements.txt")"
    echo "RUNTIME_KEY=$runtime_key"
    runtime_image="moviepilot-local:runtime"
    if $published; then
        fetch_runtime
        python3 "$root/docker/hardened/registry_pull.py" node
    fi
fi
# Mount the repository root: Vite writes ../../plugins.v2/cloudsubscribe/dist/assets.
# The frontend output must survive the temporary build container.
docker run --platform linux/amd64 --rm --user "$(id -u):$(id -g)" \
    -e HOME=/tmp -e npm_config_cache=/tmp/npm-cache "${frontend_proxy_env[@]}" \
    -v "$work/plugin:/src" -w /src/frontend/cloudsubscribe \
    "${node_image:-node:22.16.0-bookworm-slim}" sh -euc \
    'run_pnpm() {
        npx --yes pnpm@10.25.0 "$@" || {
            rc=$?
            # The temporary container is removed on exit. Classify URL errors
            # without printing npm logs, registry addresses or credentials.
            if grep -q ERR_INVALID_URL /tmp/npm-cache/_logs/*.log 2>/dev/null; then
                if grep -Eq "at getProxy |@npmcli/agent/lib/proxy" /tmp/npm-cache/_logs/*.log 2>/dev/null; then
                    echo NPM_INVALID_URL_SOURCE=proxy >&2
                else
                    echo NPM_INVALID_URL_SOURCE=unknown >&2
                fi
            fi
            exit "$rc"
        }
    }
    echo FRONTEND_STAGE=install
    run_pnpm install --frozen-lockfile
    echo FRONTEND_STAGE=build
    run_pnpm build'
frontend_dist="$work/plugin/plugins.v2/cloudsubscribe/dist"
if [ ! -s "$frontend_dist/assets/remoteEntry.js" ]; then
    echo 'CloudSubscribe frontend output missing from the plugin checkout.' >&2
    exit 1
fi
python3 "$work/mp/docker/hardened/prepare_bundle.py" \
    --plugin-repo "$work/plugin" --plugin-commit "$plugin_commit" \
    --frontend-dist "$frontend_dist" \
    --output "$work/overlay/bundle"
cp "$work/mp/docker/hardened/Dockerfile" "$work/overlay/Dockerfile"
# AI and file-manager Python overlay: no dependency or frontend-base changes.
for path in "${ai_overlay_paths[@]}"; do
    mkdir -p "$work/overlay/ai-overlay/$(dirname "$path")"
    git -C "$root" show "$head:$path" > "$work/overlay/ai-overlay/$path"
done
ai_sha="$(ai_overlay_hashes "$head")"
cp "$work/mp/docker/hardened/verify_build_inputs.py" "$work/mp/docker/hardened/prepare_browser.py" \
    "$work/mp/docker/hardened/patch_python_warnings.py" "$work/overlay/"
source "$work/mp/docker/hardened/build_base.sh"
if $make_runtime || $published; then
    if $make_runtime; then
        build_local_base
        build_runtime
    fi
    check_runtime
    cp "$work/mp/docker/hardened/Dockerfile.plugin" "$work/overlay/Dockerfile"
    base_image="$runtime_image"
else
    build_local_base
    base_image=moviepilot-local:base
fi
docker build --platform linux/amd64 "${build_proxy_args[@]}" --build-arg BASE_IMAGE="$base_image" \
    --build-arg CLOUDSUBSCRIBE_COMMIT="$plugin_commit" \
    --build-arg MP_AI_OVERLAY_SHA256="$ai_sha" \
    --label "org.opencontainers.image.revision=$head" \
    --label "org.moviepilot.cloudsubscribe.revision=$plugin_commit" \
    -t "$candidate" "$work/overlay"
docker image inspect "$candidate" --format '{{.Id}}' >/dev/null
fi
# Check the actual image offline before starting any persistent service.
check_candidate_image
python3 "$root/docker/hardened/deployment_check.py" verify-candidate "$candidate" "$plugin_commit" "$plugin_version"
echo "LOCAL_MEDIA_IMAGE_BUILD=OK"
if $start; then
    # Separate fresh defaults: never migrate, remove or chmod old installations.
    export STATE_DIR="${STATE_DIR:-/opt/mp-media}"
    export STRM_DIR="${STRM_DIR:-$STATE_DIR/strm}"
    # 影栈接管后，禁止重新创建旧 Emby 目录或启动第二个实例。
    media_dirs=("$STATE_DIR/moviepilot" "$STRM_DIR")
    external_emby=false
    if [[ -f "$STATE_DIR/.cinevault-emby-managed" ]]; then
        external_emby=true
    else
        media_dirs+=("$STATE_DIR/emby")
    fi
    for directory in "${media_dirs[@]}"; do
        if [ -L "$directory" ]; then
            echo "Refusing a symlink state directory." >&2
            exit 1
        elif [ -e "$directory" ]; then
            if [ ! -d "$directory" ] || [ "$(stat -c '%u:%g' "$directory")" != "1000:1000" ]; then
                echo "Existing media state directory requires ownership review; nothing was changed there." >&2
                exit 1
            fi
        else
            install -d -m 0750 -o 1000 -g 1000 "$directory"
        fi
    done
    # Persist an explicit or previously selected private bind across upgrades,
    # including temporary upstream checkouts. Never silently downgrade a saved IP.
    LAN_BIND="$(python3 "$root/docker/hardened/lan_binding.py" "$compose_file" "$STATE_DIR")"
    export LAN_BIND
    docker compose -f "$compose_file" config --quiet
    # Promote only after the offline smoke check and state/Compose checks succeed.
    current_image="$(docker image inspect --format '{{.Id}}' moviepilot-local:media 2>/dev/null || true)"
    candidate_image="$(docker image inspect --format '{{.Id}}' "$candidate")"
    if [ "$current_image" != "$candidate_image" ]; then
        if docker image inspect moviepilot-local:media >/dev/null 2>&1; then
            docker tag moviepilot-local:media moviepilot-local:media-previous
        fi
        docker tag "$candidate" moviepilot-local:media
    fi
    if $external_emby; then
        echo EMBY_MANAGED_BY=CINEVAULT
        # 仅等待 MP 就绪，保留插件文件和运行版本核验。
        start_mp_only() {
            local -a mp=(docker compose -f "$compose_file")
            "${mp[@]}" up -d --no-deps --wait --wait-timeout 240 moviepilot &&
                "${mp[@]}" exec -T moviepilot sh -c \
                    'test -f /app/app/plugins/cloudsubscribe/__init__.py && test -f /app/app/plugins/cloudsubscribe/dist/assets/remoteEntry.js'
        }
        if start_mp_only &&
           python3 "$root/docker/hardened/deployment_check.py" verify-running "$compose_file" "$plugin_commit" "$plugin_version"; then
            echo LOCAL_MEDIA_SERVICES_STARTED=YES
            exit 0
        fi
        if [[ -n "$current_image" && "$current_image" != "$candidate_image" ]]; then
            docker tag "$current_image" moviepilot-local:media
            start_mp_only
            echo IMAGE_ROLLBACK=OK
        fi
        exit 1
    fi
    if $published; then
        start_published
        echo "LOCAL_MEDIA_SERVICES_STARTED=YES"
        exit 0
    fi
    docker compose -f "$compose_file" up -d
    python3 "$root/docker/hardened/deployment_check.py" wait "$compose_file"
    python3 "$root/docker/hardened/deployment_check.py" verify-running "$compose_file" "$plugin_commit" "$plugin_version"
    echo "LOCAL_MEDIA_SERVICES_STARTED=YES"
fi
