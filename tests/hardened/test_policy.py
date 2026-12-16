"""Offline tests with synthetic endpoints and keys."""
import pytest

from app.runtime.hardened import LOCKED, allowed_plugin, enabled, matches_locked, validate_responses


def test_opt_in(monkeypatch):
    monkeypatch.delenv("MP_HARDENED", raising=False)
    assert not enabled()
    monkeypatch.setenv("MP_HARDENED", "1")
    assert enabled()


@pytest.mark.parametrize("name", [
    "USAGE_STATISTIC_SHARE", "PLUGIN_STATISTIC_SHARE", "SUBSCRIBE_STATISTIC_SHARE",
    "MEDIA_RECOGNIZE_SHARE", "WORKFLOW_STATISTIC_SHARE", "AI_AGENT_KNOWLEDGE_ENABLE",
    "AUTO_UPDATE_RESOURCE", "MOVIEPILOT_AUTO_UPDATE", "MOVIEPILOT_UPDATE_DEV",
])
def test_disabled_flags(name):
    assert LOCKED[name] is False
    assert matches_locked(name, "false")
    assert not matches_locked(name, True)


def test_approved_plugin():
    assert allowed_plugin("cloudsubscribe")
    assert not allowed_plugin("CloudSubscribe2")
    assert not allowed_plugin("Other")
    assert LOCKED["PLUGIN_MARKET"] == ""


def test_responses():
    url = "https://llm.example.test/v1"
    validate_responses("openai", "gpt-test", "synthetic-key", url, url + "/")
    assert LOCKED["LLM_API_PROTOCOL"] == "responses"
    assert LOCKED["LLM_WEB_SEARCH_MODE"] == "disabled"


@pytest.mark.parametrize("url", [
    "", "http://llm.example.test/v1", "https://user:pass@llm.example.test/v1",
    "https://llm.example.test/v1/responses", "https://llm.example.test/v1/chat/completions",
    "https://llm.example.test/v1?key=secret", "https://llm.example.test/v1#fragment",
    "https://api.deepseek.com", "https://llm.example.test:444/v1",
])
def test_bad_endpoint(url):
    with pytest.raises(ValueError):
        validate_responses("openai", "gpt-test", "synthetic-key", url, url)


def test_override_provider_endpoint_key():
    url = "https://llm.example.test/v1"
    for args in [
        ("deepseek", "gpt-test", "synthetic-key", url, url),
        ("openai", "gpt-test", "", url, url),
        ("openai", "", "synthetic-key", url, url),
        ("openai", "gpt-test", "synthetic-key", "https://other.example.test/v1", url),
    ]:
        with pytest.raises(ValueError):
            validate_responses(*args)


@pytest.mark.parametrize("name, expected", [
    ("COMMUNITY_MEDALS_ENABLE", False),
    ("AUTH_SITE", ""),
    ("COOKIECLOUD_ENABLE_LOCAL", False),
    ("COOKIECLOUD_KEY", None),
    ("COOKIECLOUD_PASSWORD", None),
    ("COOKIECLOUD_AUTH_HEADER", None),
    ("GITHUB_TOKEN", None),
    ("REPO_GITHUB_TOKEN", None),
    ("BROWSER_EMULATION", "cloakbrowser"),
    ("FLARESOLVERR_URL", None),
])
def test_media_only_network_defaults(name, expected):
    assert LOCKED[name] == expected
    assert matches_locked(name, expected)
    assert not matches_locked(name, "unexpected")
