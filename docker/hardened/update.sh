#!/usr/bin/env bash
# Deploy the reviewed checkout by default. Live upstream merges are preview-only.
set -euo pipefail
export GIT_TERMINAL_PROMPT=0
here="$(cd -- "$(dirname -- "$0")" && pwd)"
if [[ "${1:-}" != --with-upstream ]]; then
    # build.sh owns the reviewed plugin, frontend and resource pins.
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
