"""Opt-in local media deployment policy, not a network sandbox."""
from __future__ import annotations

import os
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any
from urllib.parse import urlsplit

BUNDLE_ROOT = "/opt/moviepilot-plugins"
PLUGIN_ID = "CloudSubscribe"
BLOCKED_UPDATE = "Hardened mode: rebuild a reviewed image instead of updating the running container."
LOCKED = MappingProxyType({
    "MOVIEPILOT_AUTO_UPDATE": False,
    "MOVIEPILOT_UPDATE_DEV": False,
    "AUTO_UPDATE_RESOURCE": False,
    "USAGE_STATISTIC_SHARE": False,
    "PLUGIN_STATISTIC_SHARE": False,
    "SUBSCRIBE_STATISTIC_SHARE": False,
    "MEDIA_RECOGNIZE_SHARE": False,
    "WORKFLOW_STATISTIC_SHARE": False,
    "PLUGIN_MARKET": "",
    "PLUGIN_AUTO_RELOAD": False,
    "PLUGIN_INSTALL_FROM_RELEASE": False,
    "PLUGIN_LOCAL_REPO_PATHS": BUNDLE_ROOT,
    "SKILL_MARKET": "",
    "COMMUNITY_MEDALS_ENABLE": False,
    "AUTH_SITE": "",
    "COOKIECLOUD_ENABLE_LOCAL": False,
    "COOKIECLOUD_KEY": None,
    "COOKIECLOUD_PASSWORD": None,
    "COOKIECLOUD_AUTH_HEADER": None,
    "GITHUB_TOKEN": None,
    "REPO_GITHUB_TOKEN": None,
    "BROWSER_EMULATION": "cloakbrowser",
    "FLARESOLVERR_URL": None,
    "AI_AGENT_KNOWLEDGE_ENABLE": False,
    "LLM_API_PROTOCOL": "responses",
    "LLM_WEB_SEARCH_MODE": "disabled",
    "LLM_VERBOSE": False,
})


def enabled() -> bool:
    return os.environ.get("MP_HARDENED", "") == "1"


def allowed_plugin(plugin_id: str) -> bool:
    return str(plugin_id or "").lower() == PLUGIN_ID.lower()


def matches_locked(key: str, value: Any) -> bool:
    if key not in LOCKED:
        return True
    expected = LOCKED[key]
    if isinstance(expected, bool):
        return value is expected or isinstance(value, str) and value.strip().lower() in (
            {"true", "1", "yes", "on"} if expected else {"false", "0", "no", "off"}
        )
    return bool(value == expected)


def validate_responses(
    provider: str,
    model: str,
    key: str,
    endpoint: object,
    configured_endpoint: object,
) -> None:
    """Require the owner's saved HTTPS endpoint; never silently fall back."""
    if provider != "openai" or not isinstance(model, str) or not model.strip():
        raise ValueError("Hardened mode requires an OpenAI-compatible Responses model.")
    if not isinstance(key, str) or not key.strip():
        raise ValueError("Configure your Responses API key first.")
    if not isinstance(endpoint, str) or not isinstance(configured_endpoint, str):
        raise ValueError("Configure your Responses API base URL first.")
    if endpoint.rstrip("/") != configured_endpoint.rstrip("/"):
        raise ValueError("Save the Responses API base URL before using it.")
    try:
        p = urlsplit(endpoint)
        hostname = p.hostname or ""
        valid = (
            p.scheme == "https" and bool(hostname) and not p.username and not p.password
            and not p.query and not p.fragment and p.port in (None, 443)
            and not p.path.rstrip("/").lower().endswith(("/responses", "/chat/completions"))
            and hostname.lower() != "api.deepseek.com"
            and not any(ord(c) <= 32 or ord(c) == 127 for c in endpoint)
        )
    except (ValueError, AttributeError):
        valid = False
    if not valid:
        raise ValueError("Use a saved HTTPS API base URL without credentials or operation suffix.")


ALLOWED_LLM_PROVIDERS = frozenset({"openai", "chatgpt"})
CHATGPT_OAUTH_ENDPOINT = "https://chatgpt.com/backend-api/codex"


def validate_chatgpt_runtime(model: str, runtime: Mapping[str, object]) -> None:
    """Accept only the existing provider's authenticated, fixed OAuth transport."""
    if not isinstance(model, str) or not model.strip():
        raise ValueError("Select a ChatGPT model first.")
    api_key = runtime.get("api_key")
    if (runtime.get("runtime") != "chatgpt" or runtime.get("auth_mode") != "oauth"
            or runtime.get("use_responses_api") is not True
            or runtime.get("base_url") != CHATGPT_OAUTH_ENDPOINT
            or not isinstance(api_key, str) or not api_key.strip()):
        raise ValueError("Complete ChatGPT device authorization first; no API-key or endpoint fallback.")
