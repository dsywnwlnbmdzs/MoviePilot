# syntax=docker/dockerfile:1
# Build-only dependency resolution on the reviewed MP base.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
USER root
ARG CLOUDSUBSCRIBE_COMMIT
COPY bundle/ /opt/moviepilot-plugins/
COPY verify_build_inputs.py /tmp/verify_build_inputs.py
RUN test -f /app/app/runtime/hardened.py \
    && /opt/venv/bin/python /tmp/verify_build_inputs.py bundle /opt/moviepilot-plugins "${CLOUDSUBSCRIBE_COMMIT}" \
    && /opt/venv/bin/python /tmp/verify_build_inputs.py snapshot /tmp/base-distributions.json \
    && /opt/venv/bin/python /tmp/verify_build_inputs.py constraints /tmp/base-constraints.txt \
    && /opt/venv/bin/python /tmp/verify_build_inputs.py validate-requirements /opt/moviepilot-plugins/plugins.v2/cloudsubscribe/requirements.txt \
    && UV_OFFLINE=0 uv pip compile --python /opt/venv/bin/python \
        --constraints /tmp/base-constraints.txt --only-binary :all: --generate-hashes \
        --no-header --no-annotate -o /opt/moviepilot-plugins/plugin-wheels.lock \
        /opt/moviepilot-plugins/plugins.v2/cloudsubscribe/requirements.txt \
    && UV_OFFLINE=0 uv pip install --python /opt/venv/bin/python --only-binary :all: \
        --no-deps --require-hashes -r /opt/moviepilot-plugins/plugin-wheels.lock \
    && /opt/venv/bin/python /tmp/verify_build_inputs.py dependency-check \
    && /opt/venv/bin/python /tmp/verify_build_inputs.py compare /tmp/base-distributions.json \
    && /opt/venv/bin/python /tmp/verify_build_inputs.py requirements /opt/moviepilot-plugins/plugins.v2/cloudsubscribe/requirements.txt
# Host-prefetched official assets are mounted read-only, not copied into an image layer.
# Verify and extract without network access.
COPY prepare_browser.py /tmp/prepare_browser.py
RUN --network=none --mount=type=bind,source=browser-artifacts,target=/tmp/browser-artifacts,readonly \
    /opt/venv/bin/python /tmp/prepare_browser.py install /tmp/browser-artifacts \
    && chmod -R a+rX,go-w /opt/moviepilot-plugins /opt/mp-browser /opt/venv \
    && rm -f /tmp/base-distributions.json /tmp/base-constraints.txt /tmp/verify_build_inputs.py /tmp/prepare_browser.py \
    && uv cache clean
ENV MP_HARDENED=1 \
    CLOAKBROWSER_BINARY_PATH=/opt/mp-browser/chrome \
    CLOAKBROWSER_AUTO_UPDATE=false \
    UV_OFFLINE=1 \
    PIP_NO_INDEX=1
EXPOSE 8097
