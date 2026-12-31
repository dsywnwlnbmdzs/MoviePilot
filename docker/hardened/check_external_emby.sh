#!/usr/bin/env bash
# 只在临时目录用模拟 Docker 检查部署阶段，覆盖普通、本地回退和预构建启动。
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
sed -n '/^if \$start; then$/,$p' "$here/build.sh" > "$tmp/start"
test -s "$tmp/start"
for marker in present absent; do
    for published in true false; do
        for check in pass fail; do
            dir="$tmp/$marker-$published-$check"
            mkdir -p "$dir"
            if [[ $marker == present ]]; then touch "$dir/.cinevault-emby-managed"; fi
            cat > "$tmp/test" <<'EOF'
set -euo pipefail
export STATE_DIR=$1
published=$2
check=$3
start=true
root=fixture
compose_file=fixture
candidate=candidate
plugin_commit=fixture
plugin_version=fixture
install() { mkdir -p "${!#}"; }
docker() {
    echo "$*" >> "$STATE_DIR/calls"
    case "$*" in
        "image inspect"*candidate) echo new ;;
        "image inspect"*) echo old ;;
    esac
}
python3() {
    echo "$*" >> "$STATE_DIR/calls"
    case "$*" in
        *lan_binding.py*) echo fixture ;;
        *verify-running*) [[ "$check" == pass ]] ;;
    esac
}
start_published() { echo legacy >> "$STATE_DIR/calls"; }
EOF
            cat "$tmp/start" >> "$tmp/test"
            rc=0
            bash "$tmp/test" "$dir" "$published" "$check" > /dev/null || rc=$?
            if [[ $marker == present ]]; then
                [[ ! -e "$dir/emby" ]]
                grep -q -- '--no-deps --wait --wait-timeout 240 moviepilot' "$dir/calls"
                grep -q 'verify-running' "$dir/calls"
                if grep -Eq 'up -d$|legacy|\.py wait ' "$dir/calls"; then exit 1; fi
                if [[ $check == fail ]]; then
                    [[ $rc == 1 ]]
                    grep -q 'tag old moviepilot-local:media' "$dir/calls"
                else
                    [[ $rc == 0 ]]
                fi
            else
                [[ -d "$dir/emby" ]]
                grep -Eq 'up -d$|legacy' "$dir/calls"
            fi
        done
    done
done
echo EXTERNAL_EMBY_CASES=8_OK
