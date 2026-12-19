#!/usr/bin/env bash
# 只使用临时 Git 仓库、模拟的 Docker 和构建脚本，不访问真实服务。
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
if (( EUID )); then exec unshare -Ur bash "$0"; fi
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
export HOME="$work" STATE_DIR="$work/state" GIT_CONFIG_NOSYSTEM=1
unset GIT_CONFIG_GLOBAL GIT_CONFIG_COUNT GIT_DIR GIT_WORK_TREE
unset MP_PLUGIN_COMMIT MP_PLUGIN_VERSION MP_PLUGIN_REPO SUDO_USER SUDO_UID MP_BUILD_PROXY
export PATH="$work/bin:$PATH"
mkdir -p "$work/bin" "$STATE_DIR" "$work/mp/docker/hardened"
git config --global user.email test@example.invalid
git config --global user.name test
git config --global protocol.allow never
git config --global protocol.file.allow always
git config --global url."file://$work/mp".insteadOf https://github.com/dsywnwlnbmdzs/MoviePilot.git
git config --global url."file://$work/plugin".insteadOf https://github.com/dsywnwlnbmdzs/MoviePilot-Plugins.git
for repo in mp plugin; do git init -q -b security/hardened "$work/$repo"; done
cp "$here/update.sh" "$work/mp/docker/hardened/"
cat > "$work/bin/docker" <<'MOCK'
#!/usr/bin/env bash
case "$1" in
    info) exit 0 ;;
    container) cat "$HOME/current" ;;
    *) exit 4 ;;
esac
MOCK
chmod +x "$work/bin/docker"
cat > "$work/mp/docker/hardened/build.sh" <<'MOCK'
#!/usr/bin/env bash
set -eu
echo "$*" >> "$HOME/calls"
[[ "$*" == '--published-base --start' && "${MP_PLUGIN_COMMIT:-}" != explicit ]] || exit 0
[[ ! -f "$HOME/fail" ]] || exit 33
[[ "$MP_PLUGIN_VERSION" == 1.7.24 ]]
MOCK
# 复用实际构建器取回快照，防止临时浅克隆与二次 fetch 不兼容。
echo 'work="$(mktemp -d "$HOME/build.XXXXXX")"; mkdir "$work/plugin"; plugin_commit="$MP_PLUGIN_COMMIT"' >> "$work/mp/docker/hardened/build.sh"
sed -n '/^git -C "\$work\/plugin" init -q/,/^test .* = "\$plugin_commit"$/p' "$here/build.sh" >> "$work/mp/docker/hardened/build.sh"
cat >> "$work/mp/docker/hardened/build.sh" <<'MOCK'
[[ "$(git -C "$work/plugin" rev-parse HEAD)" == "$MP_PLUGIN_COMMIT" ]]
[[ ! -f "$HOME/mismatch" ]] || exit 0
echo "$(git -C "$HOME/local" rev-parse HEAD) $MP_PLUGIN_COMMIT running healthy" > "$HOME/current"
MOCK
commit_fixture() {
    git -C "$work/$1" add .
    git -C "$work/$1" commit -qm fixture
}
echo '{"CloudSubscribe":{"version":"1.7.24"}}' > "$work/plugin/package.v2.json"
commit_fixture plugin
commit_fixture mp
git clone -q "$work/mp" "$work/local"
run_update() { bash "$work/local/docker/hardened/update.sh" "$@"; }
echo "$(git -C "$work/mp" rev-parse HEAD) $(git -C "$work/plugin" rev-parse HEAD) running healthy" > "$work/current"
# 在另一个进程持锁时，第二次更新不能进入构建。
if flock "$work/local" bash "$work/local/docker/hardened/update.sh" --start; then exit 1; fi
run_update --status | grep -q HEALTH=healthy
run_update --history | grep -q HISTORY_EMPTY
run_update --start | grep -q UPDATE_AVAILABLE=NO
[[ ! -e "$work/calls" ]]
echo changed > "$work/plugin/ui"
commit_fixture plugin
run_update --check | grep -q UPDATE_AVAILABLE=YES
[[ ! -e "$work/calls" ]]
run_update --start | grep -q UPDATE_SUCCESS
grep -q "$(git -C "$work/plugin" rev-parse HEAD)" "$work/current"
run_update --history | grep -q VERSION=1.7.24
echo changed > "$work/mp/app"
commit_fixture mp
run_update --check | grep -q UPDATE_AVAILABLE=YES
[[ ! -e "$work/local/app" ]]
run_update --published-base --start | grep -q UPDATE_SUCCESS
[[ -f "$work/local/app" ]]
sed -i 's/healthy/unhealthy/' "$work/current"
run_update --start | grep -q UPDATE_SUCCESS
touch "$work/fail"
echo new > "$work/plugin/ui"
commit_fixture plugin
if run_update --start; then exit 1; fi
rm "$work/fail"
touch "$work/mismatch"
if run_update --start; then exit 1; fi
[[ "$(wc -l < "$STATE_DIR/update-history.log")" == 3 ]]
echo malformed > "$work/plugin/package.v2.json"
commit_fixture plugin
if run_update --start 2>/dev/null; then exit 1; fi
echo '{"CloudSubscribe":{"version":"1.7.24"}}' > "$work/plugin/package.v2.json"
commit_fixture plugin
# 远端无法读取时不能转用过期的内置版本。
mv "$work/plugin" "$work/offline"
if run_update --start 2>/dev/null; then exit 1; fi
mv "$work/offline" "$work/plugin"
echo dirty >> "$work/local/app"
if run_update --start; then exit 1; fi
commit_fixture local
if run_update --start; then exit 1; fi
[[ "$(wc -l < "$work/calls")" == 5 ]]
run_update
run_update --resume-candidate --start
MP_PLUGIN_COMMIT=explicit run_update --published-base --start
[[ "$(wc -l < "$work/calls")" == 8 ]]
echo STABLE_UPDATE_TESTS=PASS
