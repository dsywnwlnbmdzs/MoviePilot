# Two-service local media candidate

One build command from the reviewed MP branch: `sudo bash docker/hardened/build.sh`.
It builds the MP base and the single CloudSubscribe plugin from fixed source commits,
compiles the plugin UI using the frozen pnpm lockfile, resolves plugin dependencies with
all installed MP versions constrained, creates a hash-locked wheel list, verifies
the result, and prepares the browser from the pinned MP dependency during build.
No manually prepared wheelhouse, no extra running browser container, no runtime
plugin or package installation. The script stops on dependency incompatibility.
It does not start services or change existing media.

For an explicitly requested test install, `sudo bash docker/hardened/build.sh --start` also runs an offline image smoke check, creates the separate state directories under /opt/mp-media when absent, and starts the included two-service Compose stack. It refuses existing state directories with unexpected ownership and never changes their ownership or removes old Emby/STRM data. A regular build also runs the image smoke check, but does not start persistent services.
MP is 3000, Emby is 8096, player front proxy is 8097; raw STRM resolver 9527 is not
published. The installation/update script selects a unique RFC1918 IPv4 address on the default interface if no explicit LAN_BIND or Compose .env is present; ambiguous/public-only hosts remain localhost-bound. Direct Compose starts still default to localhost. Existing explicit settings are preserved. The startup gate checks MP container health, the installed CloudSubscribe source/UI files, and Emby's public info API over the internal network. Failure exits nonzero and retains containers for diagnosis; the previous image tag is retained, not automatically restored. Plugin activation and actual cloud playback require separate acceptance. The hardened CloudSubscribe profile includes a limited default list for 115 and Quark download domains. CS_DOWNLOAD_HOSTS is an optional override; unknown destinations are rejected. The defaults are not a live-verified CDN inventory. No credentials are embedded. Configure your account,
media roots and custom Responses endpoint in the MP GUI. Enable the plugin
before scanning. Mount and internal STRM listener are set by the local profile.
The source media directory structure is preserved under Drive-115/ and Drive-Quark/.

Build is still a candidate: no Docker daemon available in the local test environment.
The locked plugin versions are selected at build time; retain the generated
lock from an accepted image before treating a rebuild as reproducible. The
base OS/toolchain images and Emby default tag are not all digest pinned.
The opaque upstream site module and its resource file are still needed by
MP startup and included at a pinned resource commit; no assertion of a
fully PT-free or externally isolated runtime. Host egress enforcement, live
MP/Emby/cloud tests and real upstream candidate rebuilds remain outstanding.
Do not deploy as a production release yet.

## Local upstream updates (no GitHub Actions)

`sudo bash docker/hardened/update.sh` fetches both hardened forks and their upstream branches into temporary local checkouts. It merges upstream without writing either remote or changing the original checkout, pins the frontend release digest and resource commit, and builds only `moviepilot-local:media-candidate`. A conflict, missing checksum, or failed build/smoke check stops before promotion. `--start` explicitly permits tagging and starting the candidate after the offline check; it retains the previous image tag and uses the original Compose file. Keep the original deployment environment settings when starting. This is not an automatic rollback of application databases or a guarantee of upstream compatibility. Review and test the upstream changes before using `--start` in production. No new workflow, registry publishing, or automatic deployment is configured.

Local regression: 7 passed using actual temporary Git repositories and simulated Docker/curl commands. Real Docker build and live upstream integration remain unverified.

Deployment check regression: 13/13 passed locally with synthetic interface and service responses. These are not real Docker or LAN acceptance tests. No extra runtime service or required environment setting was added.

If source or dependency downloads require an HTTP proxy, pass standard HTTP_PROXY and HTTPS_PROXY variables to the build command (e.g. `sudo env HTTP_PROXY=http://proxy.example.invalid:7890 HTTPS_PROXY=http://proxy.example.invalid:7890 bash docker/hardened/build.sh --start`). The build normalizes both cases and forwards standard proxy names to the temporary frontend builder and both Docker builds, without adding proxy environment entries to the runtime Compose file or Dockerfile. Registry image pulls are still handled by Docker's daemon. The system build-dependency APT step retries transient downloads. Local isolated proxy-argument tests: 10 passed; real mirror reachability and Docker builds still require host verification.

Dependency-check compatibility: the reviewed MP pyproject.toml and uv.lock deliberately exclude oss2's legacy crcmod dependency and install crcmod-plus instead. The overlay still runs uv pip check offline. Only its sole exact oss2/crcmod missing-dependency diagnostic with oss2 2.19.1 and crcmod-plus 2.3.1 is accepted, and only after a native implementation/import/CRC-32 self-test succeeds. Other errors remain fatal, including simultaneous installation of crcmod and crcmod-plus. Base-distribution comparison and plugin manifest checks are unchanged. Regression tests: 15 passed with synthetic metadata/diagnostics and mocked native imports; actual Python 3.14 Docker execution remains to be verified.

Browser build transport: when Python HTTPS downloads encounter transient TLS EOF errors, the build-only helper uses curl with HTTP/1.1, standard build proxy variables, bounded retries, HTTPS-only redirects and normal certificate verification. It downloads exclusively from the two official release origins, verifies the Ed25519-signed manifest, requested browser version and archive SHA-256 with the pinned CloakBrowser 0.6.5 package helpers, then extracts. Network failures may switch origin; signature, version or checksum failure stops immediately. The helper deliberately requires review for future CloakBrowser package versions. Local regression: 11 passed using synthetic signed artifacts and simulated network/extraction; the actual release download and container build must still be verified on the host. Runtime downloads remain disabled.

Browser transport update: supersedes the in-Docker download above. The installer prefetches the exact official release files on the host before building any image, using GitHub's asset API and official release URLs, short small-file timeouts, and bounded low-speed detection for the archive. Exact published sizes and SHA-256 digests are pinned for Linux x86_64/aarch64. Verified files are cached under /var/cache/moviepilot-local/browser when running with sudo (otherwise ~/.cache/moviepilot-local/browser). No additional settings are needed. A missing asset stops before image builds. The final Docker step mounts the artifacts read-only, uses --network=none, and independently verifies the upstream signature, version and checksum before extraction. No runtime downloads. Local helper regression: 10 passed with synthetic assets and real test-key signatures. Host proxy reachability, real downloads and Docker acceptance remain unverified.

Large browser downloads now print transferred MiB, percent and throughput every five seconds. A transfer without file growth for 30 seconds is stopped, in addition to curl's low-speed and total-time limits. Partial gzip archives are retained in the owner-only version cache and resumed when supported; a range error can restart the transfer. A per-version lock prevents concurrent download writers. Incomplete or invalid assets are never staged or installed, and exact digest plus upstream signature checks remain unchanged. Local regression: 17 tests passed, including actual child-process progress and termination, synthetic interrupted transfers and resume, and the existing signature tests. Real remote transfer behavior and Docker acceptance still require host verification.
