# Hardened local media profile (candidate)

Opt in with deployment environment MP_HARDENED=1. Original behavior remains when disabled.
Intended deployment: MP, the CloudSubscribe plugin and Emby, with no plugin clones.

- Disable the upstream telemetry/sharing settings, central Agent knowledge, online plugin/skill catalog configuration, hot plugin reload and upstream application/resource updates.
- Force OpenAI-compatible Responses, disabled web-search tools, no system proxy and no verbose LLM logs. Save the owner's HTTPS base URL (for example https://llm.example.test/v1), model and API key in MP; no key is bundled. Save the URL before testing. Explicit alternate LLM endpoints are rejected in model creation. Non-default HTTPS ports and plaintext are intentionally not admitted in this first profile.
- Only CloudSubscribe from the reviewed local repository /opt/moviepilot-plugins is admitted for installation; loading other plugin IDs and virtual instances is refused. Use a fresh config. Existing plugin data is not silently deleted.
- Startup refreshes the bundled plugin through the native install gateway even if the declared version has not changed. Requires a reviewed, read-only local index, plugin code, compiled frontend assets and preinstalled dependencies. No fallback to an online plugin.
- Both plugin dependency installation paths check the installed Python distributions instead of invoking uv. Core dependency self-repair and in-container updates are refused. Provide a reviewed browser executable via CLOAKBROWSER_BINARY_PATH. No browser sandbox or sidecar is required.
- This is a source candidate, NOT a completed Docker image or deployment script. The read-only bundle, pinned build-time dependencies/browser, network enforcement, closed no-PT site resource handling, AI tool authorization, external endpoint audits, upstream automation and real integration tests remain outstanding. These hooks are not a security boundary for untrusted Python code. Do not use a reused or externally writable application directory. Do not deploy to the public internet.

Source anchors checked against 02e987a8afd779e88e746cd8621f7c4977fb5e02. Tests added under tests/hardened; full MP integration and image build remain required.

Local verification: 22 isolated policy tests passed under Python 3.13.5; the policy/test Git blob hashes match the checked-in files. The sandbox cannot resolve github.com to clone the full repository. The startup installer, full Settings model, LLM SDK, dependency installer and Docker entrypoint have not been integration-tested.
