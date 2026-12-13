import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("deployment_check", Path(__file__).resolve().parents[1] / "deployment_check.py")
checks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checks)


@pytest.mark.parametrize("reply,expected", [
    (json.dumps({"Id": "fixture", "Version": "4.9"}), True),
    (json.dumps({"Version": "4.9"}), False),
    ("", False),
    ("Bad gateway", False),
])
def test_emby_probe_bypasses_injected_proxy(monkeypatch, reply, expected):
    monkeypatch.setenv("http_proxy", "http://proxy.invalid:7890")
    monkeypatch.setenv("NO_PROXY", "")

    def output(*args):
        if "ps" in args:
            return args[-1] + "-fixture"
        if "inspect" in args:
            return "running healthy"
        if "sh" in args:
            return "OK"
        if "curl" in args:
            i = args.index("curl")
            assert args[i+1:i+4] == ("-q", "--noproxy", "*")
            assert args[-1] == "http://emby:8096/emby/System/Info/Public"
            return reply
        raise AssertionError(args)

    monkeypatch.setattr(checks, "output", output)
    assert checks.probe("compose.yaml") == (True, True, expected)
