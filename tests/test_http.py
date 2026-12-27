"""真实 ASGI 入口的端到端测试，使用临时 SQLite，禁止 HTTP 客户端向外发请求。"""

import secrets
from collections import defaultdict, deque

import httpx
import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setenv("TRIP_DB", str(tmp_path / "http.sqlite3"))
    from app import main

    def reject_external(*args, **kwargs):
        pytest.fail("离线验收不应访问外部 HTTP 服务")

    # TestClient 使用进程内 ASGI 传输，应用自身的请求才会进入 HTTPTransport。
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", reject_external)
    monkeypatch.setattr(
        httpx.AsyncHTTPTransport, "handle_async_request", reject_external
    )
    monkeypatch.setattr(main, "_hits", defaultdict(deque))
    with TestClient(main.app) as client:
        yield client


def _register(web, name):
    response = web.post(
        "/api/auth/register",
        json={"username": name, "password": secrets.token_urlsafe(18)},
    )
    response.raise_for_status()
    return {"Authorization": "Bearer " + response.json()["token"]}


def _state(web, headers):
    response = web.get("/api/state", headers=headers)
    response.raise_for_status()
    return response.json()["trips"]


def test_guest_showcase_and_middleware(web):
    response = web.get("/api/showcase")
    response.raise_for_status()
    samples = response.json()["trips"]
    assert len(samples) == len({trip["id"] for trip in samples}) == 3
    assert all(len(trip["stops"]) >= 2 and trip["tasks"] for trip in samples)
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
    assert web.get("/api/state").status_code == 401
    assert web.get("/api/export?trip_id=1").status_code == 401
    assert web.post("/api/plan", json={"stops": []}).status_code == 422
    assert web.post("/api/plan", content=b"x" * (80 * 1024 + 1)).status_code == 413


def test_registered_trip_through_http(web):
    owner = _register(web, "出游甲")
    (original,) = _state(web, owner)
    trip_id = original["id"]
    url = f"/api/trips/{trip_id}"
    stops = url + "/stops"
    fields = {"name": "午餐集合处", "lat": 31.2304, "lng": 121.4737, "minutes": 40}
    created = web.post(stops, headers=owner, json=fields)
    created.raise_for_status()
    new_id = created.json()["id"]
    stop_url = f"{stops}/{new_id}"
    changed = web.patch(
        stop_url, headers=owner, json={"minutes": 55, "note": "提前到场"}
    )
    changed.raise_for_status()
    assert changed.json()["minutes"] == 55 and changed.json()["note"] == "提前到场"

    order = [s["id"] for s in original["stops"]]
    order.insert(1, new_id)
    reordered = web.put(url + "/order", headers=owner, json={"ids": order})
    reordered.raise_for_status()
    (trip,) = _state(web, owner)
    assert trip == reordered.json()
    assert [s["id"] for s in trip["stops"]] == order
    assert trip["stops"][1] == changed.json()

    preview = web.post(
        "/api/plan",
        headers=owner,
        json={
            "stops": trip["stops"],
            "mode": "driving",
            "optimize": True,
            "network": False,
        },
    )
    preview.raise_for_status()
    plan = preview.json()
    assert plan["source"] == "estimate" and not plan["network_used"]
    assert plan["optimized"] and sorted(plan["order"]) == sorted(order)
    assert plan["order"][0] == order[0] and plan["order"][-1] == order[-1]
    assert plan["travel_minutes"] <= plan["original_minutes"]
    assert plan["stay_minutes"] == sum(s["minutes"] for s in trip["stops"])
    assert len(plan["legs"]) == len(order) - 1
    assert _state(web, owner) == [trip]

    tasks = url + "/tasks"
    created = web.post(tasks, headers=owner, json={"title": "确认集合时间"})
    created.raise_for_status()
    task_url = f"{tasks}/{created.json()['id']}"
    done = web.patch(task_url, headers=owner, json={"done": True})
    done.raise_for_status()
    assert done.json()["done"] is True and done.json() in _state(web, owner)[0]["tasks"]
    web.delete(task_url, headers=owner).raise_for_status()
    web.delete(stop_url, headers=owner).raise_for_status()
    assert _state(web, owner) == [original]

    export_url = f"/api/export?trip_id={trip_id}"
    export = web.get(export_url, headers=owner)
    export.raise_for_status()
    assert "attachment" in export.headers["Content-Disposition"]
    files = {"file": ("journey.json", export.content, "application/json")}
    imported = web.post("/api/import", headers=owner, files=files)
    imported.raise_for_status()
    copy_id = imported.json()["trip_id"]
    assert copy_id != trip_id
    copy = web.get(f"/api/export?trip_id={copy_id}", headers=owner)
    assert copy.json() == export.json()
    before = _state(web, owner)
    assert len(before) == 2 and original in before

    outsider = _register(web, "出游乙")
    assert not {trip_id, copy_id}.intersection(t["id"] for t in _state(web, outsider))
    assert web.get(export_url, headers=outsider).status_code == 404
    assert web.post(stops, headers=outsider, json=fields).status_code == 404
    assert (
        web.patch(url, headers=outsider, json={"title": "越权改名"}).status_code == 404
    )
    assert web.delete(f"/api/trips/{copy_id}", headers=outsider).status_code == 404
    assert _state(web, owner) == before
    web.delete(f"/api/trips/{copy_id}", headers=owner).raise_for_status()
    assert _state(web, owner) == [original]
