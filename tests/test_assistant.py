"""临时数据库测试。正常用例不访问网络，模型接口单独模拟。"""

import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import assistant, core, transfer, trips

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def _account(client, name):
    response = client.post(
        "/api/auth/register",
        json={"username": name, "password": secrets.token_urlsafe(18)},
    )
    response.raise_for_status()
    return {"Authorization": "Bearer " + response.json()["token"]}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("TRIP_DB", str(tmp_path / "test.sqlite3"))
    monkeypatch.setattr(assistant, "_pending", {})
    core.init()
    trips.init()
    app = FastAPI()
    for module in (core, trips, assistant, transfer):
        app.include_router(module.router)
    with TestClient(app) as client:
        client.headers.update(_account(client, "旅人甲"))
        yield client


def _state(client):
    return client.get("/api/state").json()["trips"]


def _ask(client, text, trip_id=1, provider="rules", files=None):
    response = client.post(
        "/api/chat",
        data={"trip_id": trip_id, "message": text, "provider": provider},
        files=files,
    )
    response.raise_for_status()
    return response.json()


def _confirm(client, answer):
    response = client.post(
        "/api/chat/confirm", json={"confirmation": answer["confirmation"]}
    )
    response.raise_for_status()
    return response.json()


def _execute(client, text, trip_id):
    previous = _state(client)
    answer = _ask(client, text, trip_id)
    assert answer["confirmation"] and previous == _state(client)
    assert _confirm(client, answer)["confirmation"] is None
    return next(t for t in _state(client) if t["id"] == trip_id)


def test_trip_scoped_crud(client):
    first = _state(client)[0]
    second = client.post("/api/trips", json={"title": "远足"}).json()["id"]
    task = _execute(client, "新增任务 带上相机", second)["tasks"][0]
    number = task["id"]
    assert "带上相机" in _ask(client, "查看我的任务", second)["reply"]
    assert "带上相机" not in _ask(client, "查看我的任务", first["id"])["reply"]
    assert not _ask(client, f"删除任务 #{number}", first["id"])["confirmation"]
    updated = _execute(client, f"把任务 #{number} 改为 带好证件", second)["tasks"][0]
    assert updated["title"] == "带好证件"
    assert _execute(client, f"完成任务 #{number}", second)["tasks"][0]["done"]
    assert not _ask(client, f"不要删除任务 #{number}", second)["confirmation"]
    assert not _execute(client, f"删除任务 #{number}", second)["tasks"]
    assert _state(client)[0] == first
    places = _ask(client, "查看地点", first["id"])
    assert not places["confirmation"] and all(
        s["name"] in places["reply"] for s in first["stops"]
    )


def test_ownership_replay_and_stale_preview(client):
    payload = {"confirmation": _ask(client, "新增任务 带伞")["confirmation"]}
    other = _account(client, "旅人乙")
    assert client.get("/api/export?trip_id=1", headers=other).status_code == 404
    assert (
        client.post(
            "/api/chat", data={"trip_id": 1, "message": "查看任务"}, headers=other
        ).status_code
        == 404
    )
    assert (
        client.post("/api/chat/confirm", headers=other, json=payload).status_code == 409
    )
    with ThreadPoolExecutor(2) as pool:
        replies = [
            pool.submit(client.post, "/api/chat/confirm", json=payload)
            for _ in range(2)
        ]
    assert sorted(r.result().status_code for r in replies) == [200, 409]
    number = _state(client)[0]["tasks"][-1]["id"]
    token = _ask(client, f"删除任务 #{number}")["confirmation"]
    assistant._pending[token].expires = 0
    assert (
        client.post("/api/chat/confirm", json={"confirmation": token}).status_code
        == 409
    )
    token = _ask(client, f"删除任务 #{number}")["confirmation"]
    client.patch(f"/api/trips/1/tasks/{number}", json={"title": "带水"})
    assert (
        client.post("/api/chat/confirm", json={"confirmation": token}).status_code
        == 409
    )
    assert _state(client)[0]["tasks"][-1]["title"] == "带水"


def test_viewer_and_guest(client):
    token = _ask(client, "新增任务 带伞")["confirmation"]
    with core.connect() as db:
        db.execute("UPDATE users SET role='viewer'")
    assert not _ask(client, "查看地点")["confirmation"]
    assert (
        client.post("/api/chat/confirm", json={"confirmation": token}).status_code
        == 403
    )
    files = {"file": ("list.txt", b"data")}
    assert client.post("/api/chat", data={"trip_id": 1}, files=files).status_code == 403
    assert client.post("/api/import", files=files).status_code == 403
    client.headers.pop("Authorization")
    assert client.get("/api/ai/status").status_code == 401
    assert client.post("/api/chat", data={"trip_id": 1}).status_code == 401
    assert client.get("/api/export?trip_id=1").status_code == 401


def test_extract_local_and_guardrails(client, monkeypatch):
    monkeypatch.setenv("OLLAMA_URL", "http://127.0.0.1:11434")
    lines = [
        "# 日程",
        "待办：带水",
        "已完成：订机票",
        "计划：租车",
        "- [x] 订酒店",
        "- [ ] 申请签证",
        "明早提醒同伴",
        "已取消住宿",
    ]
    files = {"file": ("tasks.txt", "\n".join(lines).encode())}
    requests = []

    def mock_post(url, **kwargs):
        assert (
            url.host == "127.0.0.1"
            and not kwargs["follow_redirects"]
            and not kwargs["trust_env"]
        )
        requests.append(url)
        message = {"content": "[1,3,5,7,8]"}
        return httpx.Response(
            200, request=httpx.Request("POST", url), json={"message": message}
        )

    monkeypatch.setattr(assistant.httpx, "post", mock_post)
    before = _state(client)[0]
    answer = _ask(client, "提取待办", provider="auto", files=files)
    assert answer["provider"] == "ollama" and _state(client)[0] == before
    _confirm(client, answer)
    added = _state(client)[0]["tasks"][len(before["tasks"]) :]
    assert [t["title"] for t in added] == [lines[i] for i in (1, 3, 5, 6)]
    assert (
        _ask(client, "提取任务", provider="cloud", files=files)["provider"] == "rules"
    )
    monkeypatch.setenv("OLLAMA_URL", "https://example.invalid")
    assert _ask(client, "提取任务", provider="auto", files=files)["provider"] == "rules"
    assert len(requests) == 1


def test_cloud_redaction_and_offline(client, monkeypatch):
    secret = secrets.token_urlsafe(16)
    monkeypatch.setenv("CLOUD_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("CLOUD_API_KEY", secret)
    monkeypatch.setenv("CLOUD_MODEL", "demo")

    def mock_post(url, **kwargs):
        assert str(url) == "https://example.invalid/v1/chat/completions"
        assert kwargs["headers"]["Authorization"] == "Bearer " + secret
        assert kwargs["json"]["messages"][-1]["content"] == "新增任务N"
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"choices": [{"message": {"content": '{"intent":"新增任务"}'}}]},
        )

    monkeypatch.setattr(assistant.httpx, "post", mock_post)
    assert (
        _ask(client, "新增任务 联系小林 13800000000", provider="cloud")["provider"]
        == "cloud"
    )

    def offline(url, **kwargs):
        assert url.host in assistant.LOOPBACK
        raise httpx.ReadTimeout("offline")

    monkeypatch.setattr(assistant.httpx, "post", offline)
    assert _ask(client, "查看任务", provider="auto")["provider"] == "rules"
    monkeypatch.setattr(assistant, "_classify", lambda *args: "删除任务")
    assert not _ask(client, "查看任务", provider="ollama")["confirmation"]


@pytest.mark.parametrize("filename", ["stops.csv", "trip.json"])
def test_copy_without_overwrite(client, filename):
    before = _state(client)
    answer = _ask(
        client, "导入", files={"file": (filename, (EXAMPLES / filename).read_bytes())}
    )
    assert answer["confirmation"] and _state(client) == before
    trip_id = _confirm(client, answer)["trip_id"]
    assert _state(client)[:-1] == before
    export = client.get(f"/api/export?trip_id={trip_id}").json()
    assert (
        "id" not in export and len(export["stops"]) == 3 and len(export["tasks"]) == 2
    )
    assert "id" not in export["tasks"][0] and "id" not in export["stops"][0]
    raw = json.dumps({**export, "id": 1}).encode()
    other = client.post("/api/import", files={"file": ("copy.json", raw)}).json()[
        "trip_id"
    ]
    assert other not in {1, trip_id}
    assert client.get(f"/api/export?trip_id={other}").json() == export


@pytest.mark.parametrize(
    ("filename", "data", "status"),
    [
        ("bad.csv", b"name,lat,lng\nX,30,120\nY,95,120", 422),
        ("bad.csv", b"name,lat,lng\nX,30,nan", 422),
        ("bad.json", b'{"title":"X","tasks":[{"title":"Y","done":"yes"}]}', 422),
        ("bad.json", b"{", 422),
        ("bad.csv", b"\xff\xfe", 422),
        ("bad.exe", b"xyz", 415),
        ("bad.txt", b"X" * 8193, 413),
    ],
    ids=["lat", "nan", "done", "syntax", "encoding", "type", "size"],
)
def test_invalid_file(client, filename, data, status):
    before = _state(client)
    response = client.post(
        "/api/chat", data={"trip_id": 1}, files={"file": (filename, data)}
    )
    assert response.status_code == status and _state(client) == before
