# shellcheck shell=bash
# Forward only explicitly supplied standard proxy variables to build processes.
# Docker's predefined proxy build args do not require ENV or ARG declarations.
build_proxy_args=()
frontend_proxy_env=()
for name in http_proxy https_proxy no_proxy all_proxy; do
    upper="${name^^}"
    value="${!name:-${!upper:-}}"
    if [ -n "$value" ]; then
        export "$name=$value" "$upper=$value"
        build_proxy_args+=(--build-arg "$name" --build-arg "$upper")
        frontend_proxy_env+=(-e "$name" -e "$upper")
    fi
done
unset name upper value
