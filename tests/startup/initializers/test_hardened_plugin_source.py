"""Hardened startup plugin bundle admission tests."""
from types import SimpleNamespace

import pytest

from app.startup.initializers import plugins as plugins_initializer


@pytest.mark.parametrize(
    ("candidates", "expected"),
    [
        ([SimpleNamespace(id="CloudSubscribe", repo_url="local:///bundle/CloudSubscribe")], True),
        ([SimpleNamespace(id="OtherPlugin", repo_url="local:///bundle/OtherPlugin")], False),
        ([SimpleNamespace(id="CloudSubscribe", repo_url="https://example.invalid/plugin.git")], False),
        ([SimpleNamespace(id=None, repo_url="local:///bundle/CloudSubscribe")], False),
        ([SimpleNamespace(id="CloudSubscribe", repo_url=None)], False),
        (
            [
                SimpleNamespace(id="CloudSubscribe", repo_url="local:///bundle/one"),
                SimpleNamespace(id="CloudSubscribe", repo_url="local:///bundle/two"),
            ],
            False,
        ),
        ([], False),
    ],
)
def test_select_hardened_local_plugin_requires_one_approved_local_candidate(
    monkeypatch: pytest.MonkeyPatch, candidates, expected: bool
) -> None:
    """只允许唯一且通过身份、仓库类型校验的本地插件候选。"""
    monkeypatch.setattr(
        plugins_initializer, "allowed_plugin", lambda plugin_id: plugin_id == "CloudSubscribe"
    )

    selected = plugins_initializer._select_hardened_local_plugin(candidates)

    assert (selected is not None) is expected
    if expected:
        assert selected is candidates[0]
