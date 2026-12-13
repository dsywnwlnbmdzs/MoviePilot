# Local media image assembly candidate

This is an intermediate build foundation, not a released or tested Docker image. It does not access an external package registry at runtime.

1. Build the patched MP base from its reviewed source commit with docker/Dockerfile and --build-arg MP_LOCAL_MEDIA_BUILD=1 to omit the official embedded online plugin catalog. The upstream base still has other build-time inputs (including its site resources); review and pin these separately. Build only the standard Python variant initially.
2. Check out the reviewed CloudSubscribe fork at an exact commit. Build frontend/cloudsubscribe using Node 22 and pnpm 10.25.0 with the committed frozen lockfile in a separate reviewed build environment. Use that exact commit's dist output. The assembler copies plugin source from the Git object database, not the mutable worktree; the caller is responsible for frontend build provenance.
3. Run prepare_bundle.py with --plugin-repo, --plugin-commit, --frontend-dist and --output <build-context>/bundle. The resulting catalog contains exactly CloudSubscribe, its compiled UI and a SHA-256 manifest.
4. Prepare a reviewed, hash-pinned plugin-wheels.lock and corresponding local wheelhouse for the base image's Python version and architecture. It must include all additional plugin dependencies; the overlay refuses to change the base dependency versions. Also provide a reviewed browser/ tree with executable chrome and browser-manifest.json containing {"sha256": {"relative/file": "sha256..."}}. The manifest is a reproducibility check, not an independent signature. These real build inputs have not yet been produced.
5. Copy verify_build_inputs.py into that build context. Use BuildKit with docker/hardened/Dockerfile and explicit BASE_IMAGE and CLOUDSUBSCRIBE_COMMIT arguments. The overlay's dependency and validation RUN commands have network disabled. Keep CS_SCOPED_STRM and CS_EMBY_GATEWAY disabled until a test account and media library are configured.

No runtime plugin download, no new service, no browser sidecar. The base and overlay must both be built and tested before use. The auto-upstream candidate workflow, exact wheel/browser lock, deployment compose and migration, egress policy and full MP startup verification remain pending.

Isolated assembler regression: cd docker/hardened && PYTHONPATH=. python -m pytest -q tests. 6 synthetic Git/UI fixtures passed locally. No Docker build has been run.
