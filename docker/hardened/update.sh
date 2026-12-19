#!/usr/bin/env bash
# 稳定更新只跟踪自有加固分支。上游试合并只构建候选。
set -euo pipefail
export GIT_TERMINAL_PROMPT=0
here="$(cd -- "$(dirname -- "$0")" && pwd)"
# 固定来源。正常更新跟踪两个已合并分支，显式指定提交仍按原流程复现构建。
stable_ref=refs/heads/security/hardened
mp_url=https://github.com/dsywnwlnbmdzs/MoviePilot.git
plugin_url=https://github.com/dsywnwlnbmdzs/MoviePilot-Plugins.git

# sudo 启动时仍由工作区所有者同步源码，避免产生 root 所有的 Git 文件。
checkout_git() {
    "${owner_command[@]}" git -C "$root" -c http.version=HTTP/1.1 "$@"
}

# 只打印部署标识，不打印容器配置、挂载路径或代理。
running_status() {
    local line
    current_mp=unknown current_plugin=unknown health=missing
    docker info --format '{{.ServerVersion}}' >/dev/null 2>&1 || { echo DOCKER_UNAVAILABLE >&2; exit 1; }
    line="$(docker container inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}} {{index .Config.Labels "org.moviepilot.cloudsubscribe.revision"}} {{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}' mp-media-moviepilot-1 2>/dev/null || true)"
    if [[ "$line" =~ ^([a-f0-9]{40})\ ([a-f0-9]{40})\ ([a-z]+)\ ([a-z]+)$ ]]; then
        current_mp="${BASH_REMATCH[1]}"
        current_plugin="${BASH_REMATCH[2]}"
        health="${BASH_REMATCH[4]}"
        if [[ "${BASH_REMATCH[3]}" != running ]]; then health=stopped; fi
    fi
    printf 'CURRENT_MP=%s\nCURRENT_COMMIT=%s\nHEALTH=%s\n' "$current_mp" "$current_plugin" "$health"
}

# 将单次取得的提交和版本一起交给构建器。分支移动不会改变本次构建内容。
stable_update() {
    local mode="$1" root history current_mp current_plugin health target_mp target_plugin version
    local -a owner_command=()
    root="$(cd -- "$here/../.." && pwd)"
    history="${STATE_DIR:-/opt/mp-media}/update-history.log"
    if [[ "$mode" == --history ]]; then
        if [[ -f "$history" && ! -L "$history" ]]; then tail -n 30 "$history"; else echo HISTORY_EMPTY; fi
        return
    fi
    if [[ "$mode" == --status ]]; then running_status; return; fi
    if [[ "$mode" == --start ]]; then
        if (( EUID != 0 )); then echo 'Run update.sh --start with sudo.' >&2; exit 1; fi
        exec 9<"$root"
        flock -n 9 || { echo UPDATE_IN_PROGRESS >&2; exit 1; }
    fi
    running_status
    if [[ -n "${SUDO_USER:-}" && "$EUID" == 0 && "$SUDO_USER" != root ]]; then
        owner_command=(sudo -H -u "$SUDO_USER" --)
    fi
    if [[ -n "${MP_BUILD_PROXY:-}" ]]; then
        export http_proxy="$MP_BUILD_PROXY" https_proxy="$MP_BUILD_PROXY"
        if (( ${#owner_command[@]} )); then
            owner_command=(sudo -H --preserve-env=http_proxy,https_proxy -u "$SUDO_USER" --)
        fi
    fi
    if [[ "$(checkout_git symbolic-ref -q HEAD)" != "$stable_ref" ]] ||
       ! checkout_git diff --quiet HEAD --; then
        echo STOP=NEED_CLEAN_SECURITY_HARDENED >&2
        exit 1
    fi
    target_mp="$(checkout_git ls-remote --exit-code "$mp_url" "$stable_ref" | cut -f1)"
    [[ "$target_mp" =~ ^[a-f0-9]{40}$ ]] || { echo INVALID_MP_TARGET >&2; exit 1; }
    work="$(mktemp -d)"
    trap 'rm -rf -- "$work"' EXIT
    git init -q --bare "$work/plugin"
    git -C "$work/plugin" -c http.version=HTTP/1.1 fetch -q --no-tags --depth=1 "$plugin_url" "$stable_ref"
    target_plugin="$(git -C "$work/plugin" rev-parse --verify 'FETCH_HEAD^{commit}')"
    [[ "$target_plugin" =~ ^[a-f0-9]{40}$ ]] || { echo INVALID_PLUGIN_TARGET >&2; exit 1; }
    version="$(git -C "$work/plugin" show "$target_plugin:package.v2.json" | python3 -c '
import json, re, sys
v = json.load(sys.stdin)["CloudSubscribe"]["version"]
if not isinstance(v, str) or not re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", v):
    raise SystemExit("INVALID_PLUGIN_VERSION")
print(v)')"
    printf 'TARGET_MP=%s\nTARGET_COMMIT=%s\nTARGET_VERSION=%s\n' "$target_mp" "$target_plugin" "$version"
    if [[ "$target_mp" == "$current_mp" && "$target_plugin" == "$current_plugin" && "$health" == healthy ]]; then
        echo UPDATE_AVAILABLE=NO
        return
    fi
    echo UPDATE_AVAILABLE=YES
    if [[ "$mode" == --check ]]; then return; fi
    if [[ "$(checkout_git rev-parse HEAD)" != "$target_mp" ]]; then
        checkout_git fetch -q --no-tags "$mp_url" "$stable_ref"
        [[ "$(checkout_git rev-parse FETCH_HEAD)" == "$target_mp" ]] || { echo STOP=MP_TARGET_CHANGED >&2; exit 1; }
        checkout_git merge-base --is-ancestor HEAD "$target_mp" || { echo STOP=NON_FAST_FORWARD >&2; exit 1; }
        checkout_git merge -q --ff-only "$target_mp"
    fi
    [[ "$(checkout_git rev-parse HEAD)" == "$target_mp" ]] || { echo STOP=MP_REVISION_MISMATCH >&2; exit 1; }
    export MP_PLUGIN_REPO="$work/plugin" MP_PLUGIN_COMMIT="$target_plugin" MP_PLUGIN_VERSION="$version"
    bash "$here/build.sh" --published-base --start
    running_status
    if [[ "$current_mp" != "$target_mp" || "$current_plugin" != "$target_plugin" || "$health" != healthy ]]; then
        echo UPDATE_VERIFY_FAILED >&2
        exit 1
    fi
    if [[ -d "$(dirname "$history")" && ! -L "$history" ]]; then
        printf '%s MP=%s PLUGIN=%s VERSION=%s\n' "$(date -u +%FT%TZ)" "$target_mp" "$target_plugin" "$version" >>"$history" || echo HISTORY_WRITE_FAILED >&2
    fi
    echo UPDATE_SUCCESS
}

if [[ "${1:-}" != --with-upstream ]]; then
    if (( $# == 2 )) && [[ "$*" == "--published-base --start" || "$*" == "--start --published-base" ]] && [[ -z "${MP_PLUGIN_COMMIT:-}${MP_PLUGIN_REPO:-}" ]]; then
        set -- --start
    fi
    if (( $# == 1 )); then
        case "$1" in
            --status|--history|--check) stable_update "$1"; exit 0 ;;
            --start)
                if [[ -z "${MP_PLUGIN_COMMIT:-}" && -z "${MP_PLUGIN_REPO:-}" ]]; then
                    stable_update "$1"
                    exit 0
                fi ;;
        esac
    fi
    # 保持无参数仅构建、固定版本、恢复候选及其他高级参数的原有语义。
    exec bash "$here/build.sh" "$@"
fi
shift
if (( $# )); then
    echo 'Usage: update.sh --with-upstream (candidate only)' >&2
    exit 2
fi
if [[ -n "${MP_BUILD_PROXY:-}" ]]; then
    export http_proxy="$MP_BUILD_PROXY" https_proxy="$MP_BUILD_PROXY"
fi
root="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
command -v docker >/dev/null
command -v curl >/dev/null
command -v python3 >/dev/null
docker info --format '{{.ServerVersion}}' >/dev/null
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT

merge_upstream() {
    local target="$1" upstream="$2" branch="$3" fork_head upstream_head
    fork_head="$(git -C "$target" rev-parse HEAD)"
    git -C "$target" fetch --no-tags "$upstream" "refs/heads/$branch"
    upstream_head="$(git -C "$target" rev-parse FETCH_HEAD)"
    if ! git -C "$target" -c core.hooksPath=/dev/null \
        -c user.name='Local Media Build' -c user.email='local-build@example.invalid' \
        merge --no-edit --no-ff --no-gpg-sign FETCH_HEAD; then
        git -C "$target" merge --abort 2>/dev/null || true
        echo 'UPSTREAM_MERGE_CONFLICT=YES (running services untouched)' >&2
        return 1
    fi
    git -C "$target" merge-base --is-ancestor "$fork_head" HEAD
    git -C "$target" diff --check "$fork_head" HEAD
    printf 'UPSTREAM_MERGED_BRANCH=%s UPSTREAM_SHA=%s RESULT_SHA=%s\n' "$branch" "$upstream_head" "$(git -C "$target" rev-parse HEAD)"
}

git -c core.hooksPath=/dev/null clone --no-tags --single-branch --branch security/hardened \
    https://github.com/dsywnwlnbmdzs/MoviePilot.git "$work/mp"
plugin_ref="${MP_PLUGIN_REF:-security/hardened}"
if ! git check-ref-format --branch "$plugin_ref" >/dev/null 2>&1; then
    echo "Invalid MP_PLUGIN_REF." >&2
    exit 2
fi
echo "PLUGIN_SOURCE_REF=$plugin_ref"
git -c core.hooksPath=/dev/null clone --no-tags --single-branch --branch "$plugin_ref" \
    https://github.com/dsywnwlnbmdzs/MoviePilot-Plugins.git "$work/plugin"
merge_upstream "$work/mp" https://github.com/jxxghp/MoviePilot.git v3
echo "PLUGIN_STABLE_SHA=$(git -C "$work/plugin" rev-parse HEAD)"
merge_upstream "$work/plugin" https://github.com/odomu/MoviePilot-Plugins.git main

# Read the release tag as data, not as executable Python code.
MP_FRONTEND_VERSION="$(python3 - "$work/mp/version.py" <<'PY'
import ast, re, sys
from pathlib import Path
values = [ast.literal_eval(node.value) for node in ast.parse(Path(sys.argv[1]).read_text()).body
          if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'FRONTEND_VERSION' for t in node.targets)]
if len(values) != 1 or not isinstance(values[0], str) or not re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+(?:[-.][A-Za-z0-9.-]+)?', values[0]):
    raise SystemExit('Invalid frontend release tag')
print(values[0])
PY
)"
# The release API must advertise a SHA-256; never skip the checksum on a new release.
GITHUB_API_HEADERS=()
if [ -n "${GITHUB_TOKEN:-}" ]; then
    GITHUB_API_HEADERS=(-H "Authorization: Bearer ${GITHUB_TOKEN}")
fi
MP_FRONTEND_SHA256="$(curl --proto '=https' --fail --silent --show-error --max-time 30 \
    "${GITHUB_API_HEADERS[@]}" \
    "https://api.github.com/repos/jxxghp/MoviePilot-Frontend/releases/tags/$MP_FRONTEND_VERSION" | \
    python3 -c 'import json,re,sys; a=[x.get("digest", "") for x in json.load(sys.stdin)["assets"] if x.get("name")=="dist.zip"]; assert len(a)==1 and re.fullmatch(r"sha256:[0-9a-f]{64}", a[0] or ""); print(a[0][7:])')"
MP_RESOURCES_COMMIT="$(git ls-remote https://github.com/jxxghp/MoviePilot-Resources.git refs/heads/main | awk 'NR==1 {print $1}')"
export MP_PLUGIN_REPO="$work/plugin"
MP_PLUGIN_COMMIT="$(git -C "$work/plugin" rev-parse HEAD)"
MP_PLUGIN_VERSION="$(python3 - "$work/plugin/package.v2.json" <<'PY'
import json, re, sys
from pathlib import Path
value = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))["CloudSubscribe"]["version"]
if not isinstance(value, str) or not re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", value):
    raise SystemExit("Invalid CloudSubscribe version")
print(value)
PY
)"
if ! [[ "$MP_RESOURCES_COMMIT" =~ ^[0-9a-f]{40}$ && "$MP_PLUGIN_COMMIT" =~ ^[0-9a-f]{40}$ && "$MP_FRONTEND_SHA256" =~ ^[0-9a-f]{64}$ ]]; then
    echo 'UPSTREAM_SOURCE_PINS=INVALID' >&2
    exit 1
fi
export MP_FRONTEND_VERSION MP_FRONTEND_SHA256 MP_RESOURCES_COMMIT MP_PLUGIN_COMMIT MP_PLUGIN_VERSION
# Use the existing project's compose file, so the temporary checkout does not
# change its project directory or relative .env lookup. No remote writes.
export MP_DEPLOY_COMPOSE="$root/docker/hardened/compose.yaml"
bash "$work/mp/docker/hardened/build.sh" "$@"
