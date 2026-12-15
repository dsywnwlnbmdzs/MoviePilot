"""Offline tests for the hardened LLM policy."""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("policy", Path(__file__).resolve().parents[3] / "app/runtime/hardened.py")
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)


class AIPolicy(unittest.TestCase):
    def test_only_ai_choices_unlocked(self):
        self.assertNotIn("LLM_PROVIDER", policy.LOCKED)
        self.assertNotIn("LLM_USE_PROXY", policy.LOCKED)
        self.assertEqual(policy.LOCKED["LLM_API_PROTOCOL"], "responses")
        self.assertEqual(policy.LOCKED["LLM_WEB_SEARCH_MODE"], "disabled")
        self.assertFalse(policy.LOCKED["AI_AGENT_KNOWLEDGE_ENABLE"])

    def test_oauth_fixed_endpoint_and_no_fallback(self):
        runtime = dict(runtime="chatgpt", auth_mode="oauth", use_responses_api=True,
                       base_url=policy.CHATGPT_OAUTH_ENDPOINT, api_key="test-only")
        policy.validate_chatgpt_runtime("model", runtime)
        for changed in ({"auth_mode": "api_key"}, {"runtime": "openai_compatible"},
                        {"base_url": "https://example.invalid/v1"}, {"api_key": ""},
                        {"use_responses_api": False}):
            with self.assertRaises(ValueError):
                policy.validate_chatgpt_runtime("model", dict(runtime, **changed))

    def test_api_key_policy_unchanged(self):
        endpoint = "https://example.invalid/v1"
        policy.validate_responses("openai", "model", "test-only", endpoint, endpoint)
        for provider, url in (("deepseek", endpoint), ("openai", "http://example.invalid/v1"),
                              ("openai", "https://example.invalid/v1/responses")):
            with self.assertRaises(ValueError):
                policy.validate_responses(provider, "model", "test-only", url, url)


if __name__ == "__main__":
    unittest.main()
