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
MP is 3000, native Emby is 8096, and the integrated DDSRem-derived Emby 302 proxy is 8097. The native CloudSubscribe STRM resolver (9527) remains internal. The installation/update script selects a unique RFC1918 IPv4 address on the default interface if no explicit LAN_BIND or Compose .env is present; ambiguous/public-only hosts remain localhost-bound. Direct Compose starts still default to localhost. Existing explicit settings are preserved. The startup gate checks MP container health, the installed CloudSubscribe source/UI files, and Emby's public info API over the internal network. Failure exits nonzero and retains containers for diagnosis; the previous image tag is retained, not automatically restored. Plugin activation and actual cloud playback require separate acceptance. The hardened CloudSubscribe profile includes a limited default list for 115 and Quark download domains. CS_DOWNLOAD_HOSTS is an optional override; unknown destinations are rejected. The defaults are not a live-verified CDN inventory. No credentials are embedded. Configure your account,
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

## Stable updates

已安装新版脚本后，日常更新只需执行 `sudo bash ~/MoviePilot/docker/hardened/update.sh --start`。首次使用先在干净的 `security/hardened` 工作区执行 `git pull --ff-only origin security/hardened`。如存在本地改动，先检查和保留改动，不要强制重置。

- 仅跟踪自有 MoviePilot、MoviePilot-Plugins 两个仓库的 `security/hardened`。按两个提交和容器健康状态判断是否更新，同版本号的新插件提交也会构建。只快进 MP 工作区，插件版本从对应提交的 package.v2.json 读取。获取失败时退出，不回退到旧固定值。
- 使用 linux/amd64 已发布运行层，命中缓存时直接复用。候选镜像通过离线检查才会更新 moviepilot 服务，启动验证失败后沿用原有镜像回退流程。镜像回退不会还原数据库。
- `--check` 只查询，不更改检出版本、镜像或服务。前后两个仓库的目标提交分别显示为 TARGET_MP 和 TARGET_COMMIT。`--status` 只检查本机默认容器。`--history` 显示最近 30 次已验证成功的更新，记录从本版开始。
- 无参数运行仍只构建候选。`--published-base --start` 同样走自动更新。显式设置 MP_PLUGIN_COMMIT 或 MP_PLUGIN_REPO、恢复候选和其他高级构建参数仍走底层构建脚本。固定构建使用 `build.sh`。

Use `bash docker/hardened/update.sh --with-upstream` only to build a preview in temporary checkouts. This mode rejects startup options. Merge reviewed upstream changes through GitHub and update build pins before deployment.

Local regression: 7 passed using actual temporary Git repositories and simulated Docker/curl commands. Real Docker build and live upstream integration remain unverified.

Deployment check regression: 13/13 passed locally with synthetic interface and service responses. These are not real Docker or LAN acceptance tests. No extra runtime service or required environment setting was added.

If source or dependency downloads require an HTTP proxy, pass standard HTTP_PROXY and HTTPS_PROXY variables to the build command (e.g. `sudo env HTTP_PROXY=http://proxy.example.invalid:7890 HTTPS_PROXY=http://proxy.example.invalid:7890 bash docker/hardened/build.sh --start`). The build normalizes both cases and forwards standard proxy names to the temporary frontend builder and both Docker builds, without adding proxy environment entries to the runtime Compose file or Dockerfile. Registry image pulls are still handled by Docker's daemon. The system build-dependency APT step retries transient downloads. Local isolated proxy-argument tests: 10 passed; real mirror reachability and Docker builds still require host verification.

Dependency-check compatibility: the reviewed MP pyproject.toml and uv.lock deliberately exclude oss2's legacy crcmod dependency and install crcmod-plus instead. The overlay still runs uv pip check offline. Only its sole exact oss2/crcmod missing-dependency diagnostic with oss2 2.19.1 and crcmod-plus 2.3.1 is accepted, and only after a native implementation/import/CRC-32 self-test succeeds. Other errors remain fatal, including simultaneous installation of crcmod and crcmod-plus. Base-distribution comparison and plugin manifest checks are unchanged. Regression tests: 15 passed with synthetic metadata/diagnostics and mocked native imports; actual Python 3.14 Docker execution remains to be verified.

Browser build transport: when Python HTTPS downloads encounter transient TLS EOF errors, the build-only helper uses curl with HTTP/1.1, standard build proxy variables, bounded retries, HTTPS-only redirects and normal certificate verification. It downloads exclusively from the two official release origins, verifies the Ed25519-signed manifest, requested browser version and archive SHA-256 with the pinned CloakBrowser 0.6.5 package helpers, then extracts. Network failures may switch origin; signature, version or checksum failure stops immediately. The helper deliberately requires review for future CloakBrowser package versions. Local regression: 11 passed using synthetic signed artifacts and simulated network/extraction; the actual release download and container build must still be verified on the host. Runtime downloads remain disabled.

Browser transport update: supersedes the in-Docker download above. The installer prefetches the exact official release files on the host before building any image, using GitHub's asset API and official release URLs, short small-file timeouts, and bounded low-speed detection for the archive. Exact published sizes and SHA-256 digests are pinned for Linux x86_64/aarch64. Verified files are cached under /var/cache/moviepilot-local/browser when running with sudo (otherwise ~/.cache/moviepilot-local/browser). No additional settings are needed. A missing asset stops before image builds. The final Docker step mounts the artifacts read-only, uses --network=none, and independently verifies the upstream signature, version and checksum before extraction. No runtime downloads. Local helper regression: 10 passed with synthetic assets and real test-key signatures. Host proxy reachability, real downloads and Docker acceptance remain unverified.

Large browser downloads now print transferred MiB, percent and throughput every five seconds. A transfer without file growth for 30 seconds is stopped, in addition to curl's low-speed and total-time limits. Partial gzip archives are retained in the owner-only version cache and resumed when supported; a range error can restart the transfer. A per-version lock prevents concurrent download writers. Incomplete or invalid assets are never staged or installed, and exact digest plus upstream signature checks remain unchanged. Local regression: 17 tests passed, including actual child-process progress and termination, synthetic interrupted transfers and resume, and the existing signature tests. Real remote transfer behavior and Docker acceptance still require host verification.

Low-space builds: the hardened fork now sets the initial base venv COPY mode to 755 rather than 777, consistent with its build-only plugin installation policy. The overlay only changes file permissions when necessary and uses no persistent uv download cache. Browser extraction no longer triggers recursive chmod of the existing Python environment. The base image is reused only when its input label matches the exact MP commit, resource commit, frontend version and digest, and build profile; a different input rebuilds it. To deliberately rebuild the same input, remove the moviepilot-local:base tag first. On a small disk, use `sudo bash docker/hardened/build.sh --start --prune-build-cache` (preserve the proxy environment as needed). This opt-in switch prunes all unused Docker build cache and dangling images after the base is built or reused, before the overlay. It may remove cache from unrelated projects; it does not delete containers, tagged images, volumes, state or verified host browser assets. If the disk is already full before the base rebuild, free some space first. No automatic pruning is performed without the switch. Local regression: 28 tests passed across exact-input base reuse/cleanup with simulated Docker, real filesystem permission changes, and existing dependency checks. Actual image size, Docker behavior and startup still need host verification.

Resume after an offline smoke-test failure: `sudo bash docker/hardened/build.sh --resume-candidate --start` checks the already-built candidate's immutable image ID and source/CloudSubscribe/base-input labels, and only accepts an ancestor source revision whose runtime inputs are unchanged. Host-only installer, resume helper, documentation and test changes are permitted. It skips frontend, browser downloads and all Docker builds. The offline smoke process remains UID/GID 1000 with no network and now receives an isolated writable temporary HOME at /moviepilot, matching the directory ownership normally prepared by the entrypoint. The same smoke and Compose/startup gates still apply. Local regression: seven tests passed with real temporary Git repositories and simulated Docker commands; actual candidate smoke, permissions and startup still require host execution.

For manual builds, use `--require-cached-base` to refuse a full MP base rebuild on plugin-only updates; it accepts a reviewed ancestor base only when runtime source and resource/frontend pins match, ignoring a narrow list of host installer/test/documentation files. It still builds the updated plugin frontend/overlay and runs the normal offline checks. Existing candidate labels can reference a compatible ancestor base. Seven real-Git/mocked-Docker regression cases passed for base compatibility and resume; actual Docker rebuild and Emby account tests remain unverified. Enable deletion linkage explicitly in CloudSubscribe notifications; the scoped plugin supports single-file administrator deletion via 8097 only, with Webhooks used for synchronization, not destructive operations.

Internal media proxy correction: the Emby readiness curl explicitly ignores curlrc and all proxy environment variables for its fixed internal endpoint, while still requiring an actual valid Emby public-info response. The Compose runtime sets both NO_PROXY and no_proxy for the two service names, loopback and the configured LAN bind address, preserving caller-provided exclusions; it does not disable or redirect external proxy traffic. These deployment-only files are eligible for cached base reuse. Four isolated probe regressions passed; Docker runtime and other application-configured proxies still require host verification.

LAN binding persistence: the installer and upstream updater now store the selected private IPv4 binding in `${STATE_DIR:-/opt/mp-media}/.lan-bind` (owner-only mode 0600). An explicit `LAN_BIND` overrides it; on the first invocation the script imports an explicit Compose binding or the consistent existing container ports before considering automatic interface detection. Unrelated `.env` settings are not modified. A saved address that is no longer assigned stops deployment rather than reverting to localhost. Both normal updates and `--resume-candidate --start` restore this binding; bare Docker Compose calls must still provide `LAN_BIND` explicitly. Set it once with `sudo env LAN_BIND=<assigned-private-ip> bash docker/hardened/build.sh --resume-candidate --start` when the existing candidate and plugin pin match. This skips all image builds and downloads, and does not retag the previous image when the active candidate is already installed. Twelve isolated binding tests passed using simulated Docker/network inspection and real file persistence. Host Compose startup still requires verification.

### CloudSubscribe / DDSRem playback integration

CloudSubscribe embeds the vendored DDSRem EmbyReverseProxy 3.0.0 routes, browser compatibility patches and fourteen external-player launch adapters. There is one playback pipeline: authenticated final-URL cache (90 seconds) -> signed source cache (300 seconds) or fresh Emby PlaybackInfo -> CloudSubscribe provider link -> bounded HEAD redirect resolution -> 302. No separate playback daemon or extra exposed port is introduced. Use 8096 for native Emby administration and 8097 for players; 9527 remains internal. STRM files and media databases are unchanged.

The player-visible Path and DirectStreamUrl use the connected gateway origin and real container extension (e.g. stream.mkv). System Info and public System Info announce that same origin. Emby owns the media-source list, ordering, version selection and playback progress. The gateway resolves the explicitly selected source or Emby's first source without substitution. The URL cache includes authenticated token, item/version, User-Agent and device fingerprint. Exact source IDs can reuse authenticated source results across client User-Agents; unsigned or expired references are not served. Native file/download/sync and auxiliary APIs retain Emby's own authorization.

The proxy preserves User-Agent, Range, If-Range and media Accept headers during HEAD resolution, using a separate pooled HTTP client with no environment proxy or persistent cookies. Every CDN hop must pass the provider-domain policy. No Emby tokens, cookies, authorization or device IDs are forwarded to CDN requests by the gateway. 115 links with concurrent-open restrictions or provider cookie chains are not probed/cached; failed HEAD requests return the initial approved link without caching so the player may attempt its own GET. The HEAD budget is six seconds; direct URLs must not outlive their expiry or source-cache grant. Actual provider-specific playback-header requirements are retained; a link requiring credentials unavailable to the player is not silently relayed. Client-side cross-origin behavior is not under gateway control: clients may forward their own headers. CS_EMBY_TRUST_HEADER_REDIRECT=0 restores strict rejection of such requests. Emby revocation may be delayed by up to the five-minute source-cache lifetime, plus any provider URL validity after delivery.

External player links use the original fourteen DDSRem protocol handlers, container-specific URLs and subtitle paths, with signed launch URLs instead of unrestricted redirects. Browser buttons do not load third-party icons. Set CS_EMBY_EXTERNAL_PLAYERS=0 to hide external-player buttons. Wildcard credentialed CORS and arbitrary pin rules are deliberately not enabled. This integration is not a byte-for-byte unrestricted upstream installation.

Local regression: 46 new mocked playback-core tests passed on the exact committed code, including large byte offsets, multiple CDN hops, header isolation, limited-link handling, source selection hooks and signed player schemes. The candidate's offline startup check now runs the installed ASGI route smoke with real signed STRM and metadata-index code, simulated Emby/CDN and cloud downloader, 64 GiB and smaller file fixtures, version-specific paths, all 14 external-player links, subtitle routing and native download routing. The actual Docker image, complete existing suite, real 115/Quark CDN and real Infuse/player acceptance have not yet been executed in this environment; the installed-route smoke is a promotion gate, not a live playback guarantee.

Logs: EMBY302=SOURCE_CACHE_HIT, CACHE_HIT, CLIENT_PATH_8097, CDN_HEAD_FINAL, CDN_HEAD_CLIENT_CHAIN, CDN_HEAD_SKIPPED_LIMITED, CDN_HEAD_FALLBACK, DIRECT_302; EMBY302_TIMING=PLAYBACKINFO_MS, RESOLVER_MS, CDN_HEAD_MS; EMBY302_CDN_HEAD_STATUS and EMBY302_RESOLVER_STATUS are numeric. Do not collect URLs, tokens, cookies, pickcodes or request headers in support logs.

### 低磁盘空间构建与严格缓存复用

本项目使用 Linux/amd64 基础镜像 + 经过 SHA256 校验的运行时代码覆盖层。基础镜像缓存的源提交可以早于当前 MP 提交，但只有当所有变化均属于已审核的 20 个运行时覆盖模块、测试/文档及构建辅助文件时才允许复用；其他运行时或依赖变化一律拒绝。覆盖层包含 Hardened 插件隔离、AI、文件管理、事件与启动模块，不依赖旧版运行时代码。

运行 `build.sh --require-cached-base` 时，首先检查基础镜像兼容性；不兼容会输出 `CACHED_BASE_PREFLIGHT=INCOMPATIBLE` 并在下载浏览器、构建前端或启动 Docker build 之前退出，不会清理现有镜像或启动服务。兼容则输出 `CACHED_BASE_PREFLIGHT=OK`，随后只构建候选覆盖层。

`--resume-candidate` 只用于 MP 提交、插件 SHA、依赖与覆盖层全部匹配的现有候选镜像；旧 1.7.23 候选不能冒充 1.7.24。不要用 `--start` 部署尚未通过离线回归和实际播放器验收的候选。固定构建的默认值见 build.sh。

### 文件管理与 STRM 联动

在网盘订阅助手的「转存设置 → STRM 与元数据」开启「MP 文件管理改名、删除同步 STRM」并保存。默认关闭。需要同时更新 MP 和插件，启用分盘 STRM、生成及播放代理，并在 MP 与插件中连接同一 115 账号。若要通知 Emby，请启用媒体服务器刷新并选择对应服务。

仅处理 MP 文件管理器中 115 媒体根目录下的条目。改名后在后台核对新路径、账号及文件标识。删除前需读取目标，删除大目录会增加等待时间。插件只移除已确认删除且两份索引、签名与路径均匹配的本地 STRM。清理腾空的非分类目录仍由「自动清理失效 STRM」控制。可在 MP 日志检索「文件管理」与「文件管理联动」，在插件扫描历史查看文件明细。进程重启不重放未完成事件，遇到跳过或冲突时请检查索引及本地文件。

### 影栈接管 Emby 后更新 MoviePilot

影栈在原状态目录创建 `.cinevault-emby-managed` 标记后，通过本目录的构建或统一更新脚本启动时只更新 MoviePilot。脚本保留 MP 健康检查及 CloudSubscribe 运行版本核验，跳过旧 Emby 目录和旧服务。没有该标记时仍启用原双服务流程。不要用没有指定服务的 `docker compose up` 重建整个旧项目。需要手动启动时使用 `docker compose up -d --no-deps moviepilot`。回交 Emby 时由影栈脚本移除标记。
