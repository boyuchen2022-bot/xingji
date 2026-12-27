"""在 xingji 目录运行 python -m tools.check_chat。本机 Ollama 和一次性 SQLite 联合验收。"""

import json
import os
import secrets
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import assistant, core, transfer, trips

ROOT = Path(__file__).resolve().parents[1]


def _save(name: str, report: dict):
    output = ROOT / "evidence" / name
    output.parent.mkdir(exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(name)


def _state(client):
    response = client.get("/api/state")
    response.raise_for_status()
    return response.json()["trips"]


def _chat(client, trip_id, text, source, filename=None):
    before = _state(client)
    files = None
    if filename:
        files = {"file": (filename, (ROOT / "examples" / filename).read_bytes())}
    response = client.post(
        "/api/chat",
        data={"trip_id": trip_id, "message": text, "provider": source},
        files=files,
    )
    response.raise_for_status()
    answer = response.json()
    if answer["provider"] != source:
        raise RuntimeError(f"指令「{text}」未使用指定的 {source}，请检查模型。")
    assert before == _state(client)
    item = {
        "input": text,
        "provider": source,
        "reply": answer["reply"],
        "unchanged_before_confirm": True,
    }
    if filename:
        item["file"] = filename
    if answer["confirmation"]:
        data = {"confirmation": answer["confirmation"]}
        accepted = client.post("/api/chat/confirm", json=data)
        accepted.raise_for_status()
        item["result"] = accepted.json()["reply"]
        item["target_trip"] = accepted.json()["trip_id"]
        repeat = client.post("/api/chat/confirm", json=data)
        assert repeat.status_code == 409
        item["replay_http"] = repeat.status_code
    return item


def _check(client):
    checked = datetime.now().astimezone().isoformat(timespec="seconds")
    response = client.post(
        "/api/auth/register",
        json={"username": "旅行验收员", "password": secrets.token_urlsafe(20)},
    )
    response.raise_for_status()
    client.headers["Authorization"] = "Bearer " + response.json()["token"]
    status = client.get("/api/ai/status").json()
    if not status["ollama"]:
        raise RuntimeError("请先启动 Ollama 并准备指定的本地模型。")
    initial = _state(client)[0]
    trip_id = initial["id"]
    actions = [_chat(client, trip_id, "新增任务 带上相机", "ollama")]
    new = _state(client)[0]["tasks"][-1]
    assert new["title"] == "带上相机" and not new["done"]
    actions[0]["task_after"] = new
    task_id = new["id"]
    for text, title, done in [
        ("查看我的任务", "带上相机", False),
        (f"把任务 #{task_id} 改为 带好证件", "带好证件", False),
        (f"完成任务 #{task_id}", "带好证件", True),
        (f"删除任务 #{task_id}", None, None),
    ]:
        item = _chat(client, trip_id, text, "ollama")
        task = next((t for t in _state(client)[0]["tasks"] if t["id"] == task_id), None)
        if title is None:
            assert task is None
        else:
            assert task["title"] == title and task["done"] == done
        if text == "查看我的任务":
            assert "result" not in item and title in item["reply"]
        item["task_after"] = task
        actions.append(item)
    places = _chat(client, trip_id, "查看地点", "ollama")
    assert "result" not in places and all(
        s["name"] in places["reply"] for s in initial["stops"]
    )
    actions.append(places)
    assert _state(client) == [initial]
    _save(
        "03-ollama.json",
        {
            "checked_at": checked,
            "model": status["model"],
            "trip": initial["title"],
            "actions": actions,
        },
    )

    extract = _chat(client, trip_id, "提取待办", "ollama", "tasks.txt")
    original = (
        (ROOT / "examples" / "tasks.txt").read_text(encoding="utf-8").splitlines()
    )
    added = _state(client)[0]["tasks"][len(initial["tasks"]) :]
    assert [t["title"] for t in added] == [original[1], original[3]]
    extract["added"] = added
    uploads = [extract]
    for filename in ("stops.csv", "trip.json"):
        previous = _state(client)
        item = _chat(client, trip_id, "导入行程", "rules", filename)
        current = _state(client)
        assert current[:-1] == previous and current[-1]["id"] == item["target_trip"]
        assert len(current[-1]["stops"]) == 3 and len(current[-1]["tasks"]) == 2
        uploads.append(item)
    source = _state(client)[-1]["id"]
    export = client.get("/api/export", params={"trip_id": source})
    export.raise_for_status()
    copied = client.post("/api/import", files={"file": ("copy.json", export.content)})
    copied.raise_for_status()
    target = copied.json()["trip_id"]
    assert (
        target != source
        and client.get("/api/export", params={"trip_id": target}).json()
        == export.json()
    )
    previous = _state(client)
    bad = client.post(
        "/api/import",
        files={"file": ("invalid.csv", b"name,lat,lng\nX,30,121\nY,91,122")},
    )
    assert bad.status_code == 422 and _state(client) == previous
    _save(
        "05-import.json",
        {
            "checked_at": checked,
            "model": status["model"],
            "uploads": uploads,
            "export_trip": source,
            "new_trip": target,
            "roundtrip_equal": True,
            "invalid_latitude_http": bad.status_code,
            "unchanged_after_rejection": True,
        },
    )


def main():
    load_dotenv(ROOT / ".env")
    app = FastAPI()
    for module in (core, trips, assistant, transfer):
        app.include_router(module.router)
    with (
        TemporaryDirectory() as folder,
        patch.dict(os.environ, TRIP_DB=str(Path(folder) / "check.sqlite3")),
    ):
        core.init()
        trips.init()
        with TestClient(app) as client:
            _check(client)


if __name__ == "__main__":
    main()
