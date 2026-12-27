"""行迹核心功能的离线测试，全部使用独立临时数据库。"""

import secrets
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app import core, seed, trips


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("TRIP_DB", str(tmp_path / "test.sqlite3"))
    core.init()
    trips.init()
    app = FastAPI()
    app.include_router(core.router)
    app.include_router(trips.router)
    with TestClient(app) as client:
        yield client


def auth(response):
    assert response.status_code == 200
    return {"Authorization": "Bearer " + response.json()["token"]}


def register(client, name="行者甲"):
    login = {"username": name, "password": secrets.token_urlsafe(18)}
    return auth(client.post("/api/auth/register", json=login)), login


def test_registration_and_public_sample(client):
    assert client.get("/api/state").status_code == 401
    public = client.get("/api/showcase").json()
    assert [len(t["stops"]) for t in public["trips"]] == [6, 4, 4]
    headers, login = register(client)
    assert client.post("/api/auth/register", json=login).status_code == 409
    assert (
        client.post("/api/auth/register", json={**login, "role": "admin"}).status_code
        == 422
    )
    client.headers.update(headers)
    records = client.get("/api/state").json()["trips"]
    assert len(records) == 1 and records[0]["title"] == "上海一日漫游"
    assert (
        client.patch("/api/trips/1", json={"note": "我的私人安排"}).status_code == 200
    )
    assert "我的私人安排" not in client.get("/api/showcase").text
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/state").status_code == 401
    assert client.post("/api/auth/login", json=login).status_code == 200


def test_crud_and_cascade(client):
    headers, _ = register(client)
    client.headers.update(headers)
    trip = client.post(
        "/api/trips", json={"title": "海边散步", "date": "2028-02-29"}
    ).json()
    base = f"/api/trips/{trip['id']}"
    assert trip["stops"] == trip["tasks"] == []
    assert client.patch(base, json={"date": "2027-02-29"}).status_code == 422
    assert client.patch(base, json={"date": None}).json()["date"] is None
    stops = base + "/stops"
    valid = {"name": "车站", "lat": 30.25, "lng": 120.15, "minutes": 0}
    for changes in [
        {"lat": -91},
        {"lng": 181},
        {"minutes": 721},
        {"minutes": True},
        {"name": " "},
        {"id": 9},
    ]:
        assert client.post(stops, json={**valid, **changes}).status_code == 422
    stop = client.post(stops, json=valid).json()
    changed = client.patch(f"{stops}/{stop['id']}", json={"minutes": 720})
    assert changed.json() == {**stop, "minutes": 720}
    task = client.post(base + "/tasks", json={"title": "预订酒店"}).json()
    task_url = base + f"/tasks/{task['id']}"
    assert task["done"] is False
    assert client.patch(task_url, json={"done": True}).json()["done"] is True
    assert client.delete(task_url).status_code == 200
    assert client.delete(task_url).status_code == 404
    assert client.post(base + "/tasks", json={"title": "出发"}).status_code == 200
    assert client.delete(base).status_code == 200
    with core.connect() as db:
        assert not db.execute(
            "SELECT 1 FROM tasks WHERE trip_id=?", (trip["id"],)
        ).fetchone()
        assert not db.execute(
            "SELECT 1 FROM stops WHERE trip_id=?", (trip["id"],)
        ).fetchone()


def test_order_requires_permutation_and_persists(client):
    headers, _ = register(client)
    client.headers.update(headers)

    def order():
        return [s["id"] for s in client.get("/api/state").json()["trips"][0]["stops"]]

    ids = order()
    route = "/api/trips/1/order"
    for bad in [ids[:-1], [1] * 6, ids[:-1] + [777], [True] + ids[1:], []]:
        assert client.put(route, json={"ids": bad}).status_code == 422
        assert order() == ids
    assert client.put(route, json={"ids": ids[::-1]}).status_code == 200
    assert order() == ids[::-1]
    assert client.delete("/api/trips/1/stops/3").status_code == 200
    new = client.post(
        "/api/trips/1/stops", json={"name": "补充站", "lat": 30, "lng": 120}
    ).json()
    assert order() == [6, 5, 4, 2, 1, new["id"]]
    with core.connect() as db:
        positions = db.execute(
            "SELECT position FROM stops WHERE trip_id=1 ORDER BY position"
        )
        assert [s["position"] for s in positions] == list(range(6))


def test_isolation_for_trips_and_children(client):
    one, _ = register(client)
    two, _ = register(client, "行者乙")
    first = client.get("/api/state", headers=one).json()["trips"][0]
    second = client.get("/api/state", headers=two).json()["trips"][0]
    assert first["id"] != second["id"]
    client.headers.update(two)
    assert client.patch("/api/trips/1", json={"title": "越权"}).status_code == 404
    assert client.post("/api/trips/1/tasks", json={"title": "越权"}).status_code == 404
    assert client.put("/api/trips/1/order", json={"ids": []}).status_code == 404
    assert client.delete("/api/trips/1").status_code == 404
    for key in ("tasks", "stops"):
        path = f"/api/trips/{second['id']}/{key}/{first[key][0]['id']}"
        assert client.delete(path).status_code == 404
        assert client.patch(path, json={"note": "越权"}).status_code == 404
    assert client.get("/api/state", headers=one).json()["trips"] == [first]


def test_atomic_append_and_import_remap_ids(client):
    headers, _ = register(client)
    user = client.get("/api/auth/me", headers=headers).json()
    source = trips.list_state(user)["trips"][0]
    imported = trips.import_trip(user, source)
    assert imported["id"] != source["id"]
    assert imported["stops"][0]["id"] != source["stops"][0]["id"]
    assert imported["tasks"][0]["id"] != source["tasks"][0]["id"]
    stop = {"name": "车站", "lat": 30.25, "lng": 120.15}
    with pytest.raises(HTTPException):
        trips.append_items(user, source["id"], [stop] * 5, [{"title": "不应写入"}])
    with pytest.raises(HTTPException):
        trips.import_trip(
            user, {**source, "tasks": [{"title": "正常"}, {"title": " "}]}
        )
    assert trips.list_state(user)["trips"] == [source, imported]


def test_concurrent_stop_limit(client):
    headers, _ = register(client)
    user = client.get("/api/auth/me", headers=headers).json()

    def add(i):
        try:
            trips.create_stop(user, 1, {"name": f"追加站点{i}", "lat": 31, "lng": 121})
        except HTTPException as exc:
            return exc.status_code
        return 200

    with ThreadPoolExecutor(max_workers=6) as pool:
        statuses = list(pool.map(add, range(6)))
    assert sorted(statuses) == [200] * 4 + [422] * 2
    assert len(trips.list_state(user)["trips"][0]["stops"]) == 10


def test_role_change_and_expiry(client):
    admin, _ = register(client, "管理员")
    target, login = register(client)
    with core.connect() as db:
        db.execute("UPDATE users SET role='admin' WHERE id=1")
    assert client.get("/api/admin/users", headers=target).status_code == 403
    assert client.get("/api/admin/users", headers=admin).status_code == 200
    viewer = {"role": "viewer"}
    assert (
        client.patch("/api/admin/users/1", headers=admin, json=viewer).status_code
        == 409
    )
    assert (
        client.patch("/api/admin/users/2", headers=admin, json=viewer).status_code
        == 200
    )
    assert client.get("/api/auth/me", headers=target).status_code == 401
    fresh = auth(client.post("/api/auth/login", json=login))
    assert client.get("/api/state", headers=fresh).status_code == 200
    assert (
        client.post("/api/trips", headers=fresh, json={"title": "新行程"}).status_code
        == 403
    )
    assert client.delete("/api/trips/2", headers=fresh).status_code == 403
    with core.connect() as db:
        db.execute("UPDATE sessions SET expires_at=0")
    assert client.get("/api/auth/me", headers=fresh).status_code == 401


def test_seed_idempotent(client, tmp_path):
    assert seed.seed() is True
    assert (tmp_path / "accounts.txt").is_file()
    assert seed.seed() is False
    with core.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 3
        assert db.execute("SELECT COUNT(*) FROM trips").fetchone()[0] == 9
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
