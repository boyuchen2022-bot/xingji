from fastapi.testclient import TestClient


def test_web(tmp_path, monkeypatch):
    monkeypatch.setenv("TRIP_DB", str(tmp_path / "test.sqlite3"))
    from app.main import app

    with TestClient(app) as c:
        assert c.get("/api/health").json()["service"] == "xingji"
        assert "行迹" in c.get("/").text
        assert c.get("/static/logo.svg").status_code == 200
