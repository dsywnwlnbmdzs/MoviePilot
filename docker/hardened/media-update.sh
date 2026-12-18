#!/usr/bin/env bash
# Invoke as the owner of the MoviePilot checkout. Only Docker steps need sudo.
set -euo pipefail
usage() {
    cat <<'HELP'
MoviePilot 媒体服务管理
用法：bash ~/MoviePilot/docker/hardened/media-update.sh [命令]

  --update       前台更新，完成后验证服务
  --background   同步代码后在后台更新，服务启动后可断开 SSH
  --status       查看任务状态和最近结果
  --logs         查看最近的操作日志，任务运行时持续跟踪（Ctrl+C 退出查看）
  --disk         查看文件系统及 Docker 空间占用
  --clean        清理无标签且无容器引用的旧 MP 镜像、已迁移的旧基础镜像标签、试验镜像及未使用的 Docker 构建缓存
  --rollback     切换到上一版 MoviePilot 镜像并验证，不回退数据库
  -h, --help     显示本帮助（默认）

首次更新请设置 MP_BUILD_PROXY，使用 --update 完成可能需要的 GHCR 认证。
HELP
}

if (( $# == 0 )); then usage; exit 0; fi
case "$1" in
    --after-sync) [[ $# == 3 && ( "$2" == --update || "$2" == --background ) && "$3" =~ ^[a-f0-9]{40}$ ]] || exit 2 ;;
    --deploy) [[ $# == 2 && $EUID == 0 && "$2" =~ ^[a-f0-9]{40}$ ]] || exit 2 ;;
    --control) [[ $# == 2 && $EUID == 0 && "$2" =~ ^--(logs|status|disk|clean|rollback)$ ]] || exit 2 ;;
    *) if (( $# != 1 )); then usage >&2; exit 2; fi
       case "$1" in
           -h|--help) usage; exit 0 ;;
           --update|--background|--status|--logs|--disk|--clean|--rollback) ;;
           *) usage >&2; exit 2 ;;
       esac ;;
esac

here="$(cd -- "$(dirname "$0")" && pwd)"
root="$(cd "$here/../.." && pwd)"
cd "$root"

load_proxy() {
    local proxy_file="$1"
    [[ -f "$proxy_file" && ! -L "$proxy_file" && -s "$proxy_file" ]] || { echo 'Set MP_BUILD_PROXY on first use.' >&2; exit 2; }
    read -r MP_BUILD_PROXY < "$proxy_file"
    [[ "$MP_BUILD_PROXY" =~ ^https?://[a-zA-Z0-9.-]+:[0-9]{1,5}$ ]] || { echo INVALID_SAVED_PROXY >&2; exit 2; }
    export MP_BUILD_PROXY
}

if [[ "$1" == --update || "$1" == --background ]]; then
    export NO_PROXY=localhost,127.0.0.1,::1,emby,moviepilot
    export no_proxy="$NO_PROXY"
    proxy_file="$(git rev-parse --git-path mp-media-proxy)"
    if [[ -n "${MP_BUILD_PROXY:-}" ]]; then
        [[ "$MP_BUILD_PROXY" =~ ^https?://[a-zA-Z0-9.-]+:[0-9]{1,5}$ ]] || exit 2
        (umask 077; printf '%s\n' "$MP_BUILD_PROXY" > "$proxy_file")
    fi
    load_proxy "$proxy_file"
    export GIT_TERMINAL_PROMPT=0
    [[ $(git branch --show-current) == security/hardened ]] || { echo WRONG_BRANCH >&2; exit 1; }
    git diff --quiet HEAD -- || { echo LOCAL_CHANGES >&2; exit 1; }
    git -c http.proxy="$MP_BUILD_PROXY" -c http.version=HTTP/1.1 fetch --no-tags origin security/hardened
    target=$(git rev-parse FETCH_HEAD)
    git merge-base --is-ancestor HEAD "$target" || { echo NOT_FAST_FORWARD >&2; exit 1; }
    git merge --ff-only "$target"
    # Bash has already parsed this entire block. Replace it before dispatching
    # either mode, even when the fast-forward changed the launcher itself.
    exec /bin/bash "$here/media-update.sh" --after-sync "$1" "$target"
fi

if [[ "$1" == --after-sync ]]; then
    shift
    target="$2"
    [[ $(git branch --show-current) == security/hardened && $(git rev-parse HEAD) == "$target" ]] ||
        { echo CHECKOUT_CHANGED >&2; exit 1; }
    git diff --quiet HEAD -- || { echo LOCAL_CHANGES >&2; exit 1; }
    if [[ "$1" == --background ]]; then
        sudo systemd-run --unit=mp-media-update --collect \
            --working-directory="$root" \
            /bin/bash "$here/media-update.sh" --deploy "$target"
        echo '后台任务已提交，使用 --status 或 --logs 查看结果。'
        exit 0
    fi
    exec sudo bash "$here/media-update.sh" --deploy "$target"
fi
if [[ "$1" != --deploy && "$1" != --control ]]; then
    exec sudo bash "$here/media-update.sh" --control "$1"
fi

log_dir=/var/log/mp-media-update
scratch=/var/cache/mp-media-update
lock=/run/lock/mp-media-update.lock
if [[ "$1" == --control ]]; then
    case "$2" in
        --disk)
            data="$(docker info --format '{{.DockerRootDir}}')"
            if [[ "$(stat -c %d /)" == "$(stat -c %d "$data")" ]]; then
                df -h /
            else
                df -h / "$data"
            fi
            docker system df
            exit 0 ;;
        --status|--logs)
            running=false
            if [[ -e "$lock" ]] && ! flock -n "$lock" true; then running=true; fi
            if [[ "$2" == --status ]]; then
                if $running; then echo STATE=RUNNING; else echo STATE=IDLE; fi
                if [[ -s "$log_dir/latest" ]]; then tail -n 3 "$log_dir/latest"; fi
            elif [[ ! -f "$log_dir/latest" ]]; then
                echo '暂无操作日志。'
            elif $running; then
                tail -n 100 -F "$log_dir/latest"
            else
                tail -n 100 "$log_dir/latest"
            fi
            exit 0 ;;
    esac
fi
exec 9>"$lock"
flock -n 9 || { echo UPDATE_ALREADY_RUNNING >&2; exit 1; }
source "$here/media-space.sh"

rollback_image() {
    local current previous compose_file LAN_BIND
    current="$(image_id moviepilot-local:media)"
    previous="$(image_id moviepilot-local:media-previous)"
    [[ -n "$current" && -n "$previous" && "$current" != "$previous" ]] || {
        echo NO_DISTINCT_PREVIOUS_IMAGE >&2; return 1;
    }
    compose_file="$here/compose.yaml"
    export STATE_DIR=/opt/mp-media STRM_DIR=/opt/mp-media/strm
    LAN_BIND="$(python3 "$here/lan_binding.py" "$compose_file" "$STATE_DIR")"
    export LAN_BIND
    local -a compose=(docker compose -f "$compose_file")
    "${compose[@]}" config --quiet
    docker tag "$previous" moviepilot-local:media
    if "${compose[@]}" up -d --no-deps moviepilot &&
       python3 "$here/deployment_check.py" wait "$compose_file"; then
        docker tag "$current" moviepilot-local:media-previous
        echo IMAGE_ROLLBACK=OK
    else
        echo ROLLBACK_FAILED=RESTORING_CURRENT >&2
        docker tag "$current" moviepilot-local:media
        "${compose[@]}" up -d --no-deps moviepilot
        python3 "$here/deployment_check.py" wait "$compose_file"
        return 1
    fi
}

# The same flock protects clean, foreground and systemd operations. Only
# remove our own temporary trees. Do not scan unrelated /tmp directories.
clean_scratch() {
    local dir
    [[ ! -L "$scratch" ]] || return 1
    install -d -m 0700 "$scratch"
    for dir in "$scratch"/run-????????; do
        [[ -d "$dir" && ! -L "$dir" && -O "$dir" ]] || continue
        rm -rf --one-file-system -- "$dir"
        echo STALE_UPDATE_TEMP_REMOVED=YES
    done
}

perform_operation() {
    if [[ "$1" == --control ]]; then
        case "$2" in
            --clean) clean_scratch; prepare_space force ;;
            --rollback) rollback_image ;;
        esac
        return
    fi
    export GIT_CONFIG_COUNT=2 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0="$root"
    export GIT_CONFIG_KEY_1=http.version GIT_CONFIG_VALUE_1=HTTP/1.1
    [[ $(git rev-parse HEAD) == "$2" ]] && git diff --quiet HEAD -- || exit 1
    # Read the saved value inside the service, even with an empty environment.
    load_proxy "$(git rev-parse --git-path mp-media-proxy)"
    unset MP_PLUGIN_REPO MP_PLUGIN_COMMIT MP_PLUGIN_VERSION MP_FRONTEND_VERSION MP_RESOURCES_COMMIT MP_FRONTEND_SHA256
    export NO_PROXY=localhost,127.0.0.1,::1,emby,moviepilot
    export no_proxy="$NO_PROXY"
    clean_scratch
    prepare_space
    TMPDIR="$(mktemp -d "$scratch/run-XXXXXXXX")"
    export TMPDIR
    trap 'rm -rf --one-file-system -- "$TMPDIR"' EXIT
    old_previous="$(image_id moviepilot-local:media-previous)"
    bash "$here/update.sh" --published-base --start
    # A replaced rollback image may now be dangling. Never force-remove tagged or in-use images.
    if [[ "$old_previous" =~ ^sha256:[0-9a-f]{64}$ ]] &&
       [[ $(docker image inspect --format '{{len .RepoTags}} {{len .RepoDigests}}' "$old_previous" 2>/dev/null) == '0 0' ]]; then
        docker image rm "$old_previous" >/dev/null 2>&1 || true
    fi
    echo UPDATE_SUCCESS
}

install -d -m 0700 "$log_dir"
log="$(mktemp "$log_dir/run-$(date +%Y%m%d-%H%M%S)-XXXXXX")"
ln -sfn "$log" "$log_dir/latest"
# Only rotate files owned by this tool.
mapfile -t history_files < <(find "$log_dir" -maxdepth 1 -type f -name 'run-*' -printf '%T@ %p\n' | sort -nr | cut -d' ' -f2-)
if (( ${#history_files[@]} > 30 )); then rm -f -- "${history_files[@]:30}"; fi
operation="$2"
if [[ "$1" == --deploy ]]; then operation=--update; fi
echo "LOG=$log"
echo "START=$(date -Is) OPERATION=$operation" | tee "$log"
# Keep stdin attached for a first-time foreground registry login.
set +e
( set -e; perform_operation "$@" ) 2>&1 | python3 -u "$here/media_log.py" | tee -a "$log"
result=$?
set -e
echo "END=$(date -Is) OPERATION=$operation EXIT=$result" | tee -a "$log"
exit "$result"
