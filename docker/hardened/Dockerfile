# syntax=docker/dockerfile:1
# Build-only dependency resolution on the reviewed MP base.
ARG BASE_IMAGE=moviepilot-local:base
FROM ${BASE_IMAGE}
USER root
ARG CLOUDSUBSCRIBE_COMMIT
ARG MP_PROJECTION_SHA256
COPY projection.py /tmp/mp-projection.py
RUN /opt/venv/bin/python -c 'import hashlib,os,sys; from pathlib import Path; p=Path("/tmp/mp-projection.py"); raw=p.read_bytes(); assert hashlib.sha256(raw).hexdigest()==sys.argv[1]; dst=Path("/app/app/runtime/extensions/plugin/projection.py"); assert dst.is_file() and not dst.is_symlink(); compile(raw,str(dst),"exec"); dst.write_bytes(raw); os.chmod(dst,0o644); p.unlink()' "${MP_PROJECTION_SHA256}"
ARG MP_AI_OVERLAY_SHA256
COPY ai-overlay/ /tmp/mp-ai-overlay/
RUN /opt/venv/bin/python -c 'import hashlib,os,sys,shutil; from pathlib import Path; paths=["app/runtime/hardened.py","app/agent/llm/helper.py","app/agent/llm/catalog.py","app/agent/llm/provider.py","app/api/endpoints/storage.py","app/runtime/event/contracts.py","app/schemas/event.py","app/schemas/exports.py","app/schemas/types.py"]; hashes=sys.argv[1].split(":"); assert len(hashes)==len(paths); src=Path("/tmp/mp-ai-overlay"); raws=[(src/p).read_bytes() for p in paths]; assert [hashlib.sha256(raw).hexdigest() for raw in raws]==hashes; dsts=[Path("/app")/p for p in paths]; assert all(p.is_file() and not p.is_symlink() for p in dsts); [compile(raw,str(p),"exec") for p,raw in zip(dsts,raws)]; [(p.write_bytes(raw),os.chmod(p,0o644)) for p,raw in zip(dsts,raws)]; shutil.rmtree(src)' "${MP_AI_OVERLAY_SHA256}"
COPY bundle/ /opt/moviepilot-plugins/
COPY verify_build_inputs.py /tmp/verify_build_inputs.py
COPY patch_python_warnings.py /opt/venv/mp_python_compat.py
RUN umask 022 \
    && test -f /app/app/runtime/hardened.py \
    && /opt/venv/bin/python /tmp/verify_build_inputs.py bundle /opt/moviepilot-plugins "${CLOUDSUBSCRIBE_COMMIT}" \
    && /opt/venv/bin/python /tmp/verify_build_inputs.py snapshot /tmp/base-distributions.json \
    && /opt/venv/bin/python /tmp/verify_build_inputs.py constraints /tmp/base-constraints.txt \
    && /opt/venv/bin/python /tmp/verify_build_inputs.py validate-requirements /opt/moviepilot-plugins/plugins.v2/cloudsubscribe/requirements.txt \
    && UV_OFFLINE=0 UV_NO_CACHE=1 uv pip compile --python /opt/venv/bin/python \
        --constraints /tmp/base-constraints.txt --only-binary :all: --generate-hashes \
        --no-header --no-annotate -o /opt/moviepilot-plugins/plugin-wheels.lock \
        /opt/moviepilot-plugins/plugins.v2/cloudsubscribe/requirements.txt \
    && UV_OFFLINE=0 UV_NO_CACHE=1 uv pip install --python /opt/venv/bin/python --only-binary :all: \
        --no-deps --require-hashes -r /opt/moviepilot-plugins/plugin-wheels.lock \
    && /opt/venv/bin/python /opt/venv/mp_python_compat.py apply \
    && /opt/venv/bin/python /tmp/verify_build_inputs.py dependency-check \
    && /opt/venv/bin/python /tmp/verify_build_inputs.py compare /tmp/base-distributions.json \
    && /opt/venv/bin/python /tmp/verify_build_inputs.py requirements /opt/moviepilot-plugins/plugins.v2/cloudsubscribe/requirements.txt \
    && /opt/venv/bin/python /tmp/verify_build_inputs.py seal-permissions /opt/venv /opt/moviepilot-plugins
# Host-prefetched official assets are mounted read-only, not copied into an image layer.
# Verify and extract without network access.
COPY prepare_browser.py /tmp/prepare_browser.py
RUN --network=none --mount=type=bind,source=browser-artifacts,target=/tmp/browser-artifacts,readonly \
    /opt/venv/bin/python /tmp/prepare_browser.py install /tmp/browser-artifacts \
    && chmod -R a+rX,go-w /opt/mp-browser \
    && rm -f /tmp/base-distributions.json /tmp/base-constraints.txt /tmp/verify_build_inputs.py /tmp/prepare_browser.py
ENV MP_HARDENED=1 \
    CLOAKBROWSER_BINARY_PATH=/opt/mp-browser/chrome \
    CLOAKBROWSER_AUTO_UPDATE=false \
    UV_OFFLINE=1 \
    PIP_NO_INDEX=1
EXPOSE 8097
