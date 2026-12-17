#!/usr/bin/env bash
# Invoke as the owner of the MoviePilot checkout. Only Docker steps need sudo.
set -euo pipefail
here="$(cd -- "$(dirname "$0")" && pwd)"
root="$(cd "$here/../.." && pwd)"
cd "$root"
if [[ $# == 0 ]]; then
    export NO_PROXY=localhost,127.0.0.1,::1,emby,moviepilot
    export no_proxy="$NO_PROXY"
    proxy_file="$(git rev-parse --git-path mp-media-proxy)"
    if [[ -n "${MP_BUILD_PROXY:-}" ]]; then
        [[ "$MP_BUILD_PROXY" =~ ^https?://[a-zA-Z0-9.-]+:[0-9]{1,5}$ ]] || exit 2
        (umask 077; printf '%s\n' "$MP_BUILD_PROXY" > "$proxy_file")
    fi
    [[ -s "$proxy_file" ]] || { echo 'Set MP_BUILD_PROXY on first use.' >&2; exit 2; }
    read -r MP_BUILD_PROXY < "$proxy_file"
    [[ "$MP_BUILD_PROXY" =~ ^https?://[a-zA-Z0-9.-]+:[0-9]{1,5}$ ]] || exit 2
    export MP_BUILD_PROXY GIT_TERMINAL_PROMPT=0
    [[ $(git branch --show-current) == security/hardened ]] || { echo WRONG_BRANCH >&2; exit 1; }
    git diff --quiet HEAD -- || { echo LOCAL_CHANGES >&2; exit 1; }
    git -c http.proxy="$MP_BUILD_PROXY" -c http.version=HTTP/1.1 fetch --no-tags origin security/hardened
    target=$(git rev-parse FETCH_HEAD)
    git merge-base --is-ancestor HEAD "$target" || { echo NOT_FAST_FORWARD >&2; exit 1; }
    git merge --ff-only "$target"
    exec sudo --preserve-env=MP_BUILD_PROXY bash "$here/media-update.sh" --deploy "$target"
fi
[[ $# == 2 && "$1" == --deploy && $EUID == 0 && -n "${MP_BUILD_PROXY:-}" ]] || exit 2
exec 9>/run/lock/mp-media-update.lock
flock -n 9 || { echo UPDATE_ALREADY_RUNNING >&2; exit 1; }
export GIT_CONFIG_COUNT=2 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0="$root"
export GIT_CONFIG_KEY_1=http.version GIT_CONFIG_VALUE_1=HTTP/1.1
[[ $(git rev-parse HEAD) == "$2" ]] && git diff --quiet HEAD -- || exit 1
unset MP_PLUGIN_REPO MP_PLUGIN_COMMIT MP_PLUGIN_VERSION MP_FRONTEND_VERSION MP_RESOURCES_COMMIT MP_FRONTEND_SHA256
export NO_PROXY=localhost,127.0.0.1,::1,emby,moviepilot
export no_proxy="$NO_PROXY"
source "$here/media-space.sh"
prepare_space
old_previous="$(image_id moviepilot-local:media-previous)"
bash "$here/update.sh" --published-base --start
# A replaced rollback image may now be dangling. Never force-remove tagged or in-use images.
if [[ "$old_previous" =~ ^sha256:[0-9a-f]{64}$ ]] &&
   [[ $(docker image inspect --format '{{len .RepoTags}} {{len .RepoDigests}}' "$old_previous" 2>/dev/null) == '0 0' ]]; then
    docker image rm "$old_previous" >/dev/null 2>&1 || true
fi
echo UPDATE_SUCCESS
