# syntax=docker/dockerfile:1
# Offline overlay on a reviewed patched MP base. Requires BuildKit.
ARG BASE_IMAGE
FROM ${BASE_IMAGE} AS reviewed_dependencies
USER root
ARG CLOUDSUBSCRIBE_COMMIT
COPY bundle/ /opt/moviepilot-plugins/
COPY plugin-wheels.lock /tmp/plugin-wheels.lock
COPY verify_build_inputs.py /tmp/verify_build_inputs.py
RUN --network=none test -f /app/app/runtime/hardened.py \
    && /opt/venv/bin/python /tmp/verify_build_inputs.py bundle /opt/moviepilot-plugins "${CLOUDSUBSCRIBE_COMMIT}" \
    && /opt/venv/bin/python /tmp/verify_build_inputs.py snapshot /tmp/base-distributions.json
RUN --network=none --mount=type=bind,source=wheelhouse,target=/tmp/wheelhouse,readonly \
    UV_OFFLINE=1 uv pip install --python /opt/venv/bin/python \
        --no-index --find-links /tmp/wheelhouse --only-binary :all: --no-deps \
        --require-hashes -r /tmp/plugin-wheels.lock \
    && uv pip check --python /opt/venv/bin/python \
    && /opt/venv/bin/python /tmp/verify_build_inputs.py compare /tmp/base-distributions.json \
    && /opt/venv/bin/python /tmp/verify_build_inputs.py requirements /opt/moviepilot-plugins/plugins.v2/cloudsubscribe/requirements.txt
FROM ${BASE_IMAGE}
USER root
COPY --from=reviewed_dependencies /opt/venv/ /opt/venv/
COPY --from=reviewed_dependencies /opt/moviepilot-plugins/ /opt/moviepilot-plugins/
COPY browser/ /opt/mp-browser/
COPY browser-manifest.json /tmp/browser-manifest.json
COPY verify_build_inputs.py /tmp/verify_build_inputs.py
RUN --network=none /opt/venv/bin/python /tmp/verify_build_inputs.py browser /opt/mp-browser /tmp/browser-manifest.json \
    && test -x /opt/mp-browser/chrome \
    && chmod -R a+rX,go-w /opt/moviepilot-plugins /opt/mp-browser /opt/venv \
    && rm -f /tmp/browser-manifest.json /tmp/verify_build_inputs.py
ENV MP_HARDENED=1 \
    CLOAKBROWSER_BINARY_PATH=/opt/mp-browser/chrome \
    CLOAKBROWSER_AUTO_UPDATE=false \
    UV_OFFLINE=1 \
    PIP_NO_INDEX=1
EXPOSE 8097
