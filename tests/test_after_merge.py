"""验证更新脚本不改变服务暴露范围。测试不会操作实际服务。"""

from subprocess import CalledProcessError
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tools import after_merge as update


@pytest.fixture
def fake(tmp_path, monkeypatch):
    serve = SimpleNamespace(
        DATA=tmp_path,
        ROOT=tmp_path,
        URL=tmp_path / "public_url.txt",
        PUBLIC=update.serve.PUBLIC,
        LOCAL=update.serve.LOCAL,
        running=lambda: True,
        healthy=lambda base: True,
    )
    monkeypatch.setattr(update, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(update, "serve", serve)
    monkeypatch.setattr(
        update,
        "subprocess",
        SimpleNamespace(check_output=lambda *args, **kwargs: "main\n"),
    )
    calls = Mock()
    monkeypatch.setattr(update, "run", calls)
    return serve, calls


@pytest.mark.parametrize(
    "address,expected",
    [("", False), ("https://example.com", False), ("https://abcde.srv.us", True)],
)
def test_restart_mode(fake, address, expected):
    serve, calls = fake
    if address:
        serve.URL.write_text(address, encoding="utf-8")
    update.main()
    steps = [c.args[0] for c in calls.call_args_list]
    assert steps[0][:2] == ["-m", "pytest"] and steps[1][:2] == ["-m", "ruff"]
    assert steps[2] == ["tools/serve.py", "stop"]
    assert steps[3] == ["tools/serve.py", "start"] + (["--public"] if expected else [])


def test_no_restart_after_failure(fake):
    _, calls = fake
    calls.side_effect = CalledProcessError(1, "pytest")
    with pytest.raises(CalledProcessError):
        update.main()
    assert calls.call_count == 1


def test_idle_service_is_not_started(fake):
    serve, calls = fake
    serve.running = lambda: False
    update.main()
    calls.assert_not_called()
