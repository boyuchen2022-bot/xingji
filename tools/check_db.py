"""在独立临时库实测任务增查改删与权限。运行 python tools/check_db.py。"""

import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]


def expect(actual, expected):
    if actual != expected:
        raise RuntimeError(f"核验失败，预期 {expected!r}，实际 {actual!r}")


def run(db: Path, sqlite: str):
    sys.path.insert(0, str(ROOT))
    from app import core, trips

    expect(core.db_path(), db.resolve())
    core.init()
    trips.init()
    app = FastAPI()
    app.include_router(core.router)
    app.include_router(trips.router)

    def query(sql):
        result = subprocess.run(
            [
                sqlite,
                "-batch",
                "-bail",
                "-json",
                db.name,
                "PRAGMA foreign_keys=ON; " + sql,
            ],
            cwd=db.parent,
            capture_output=True,
            check=True,
            encoding="utf-8",
            timeout=15,
        ).stdout.strip()
        return json.loads(result) if result else []

    info = {
        "环境": "FastAPI TestClient + 本机 sqlite3 命令行，独立临时数据库",
        "sqlite3": query("SELECT sqlite_version() AS version;")[0]["version"],
        "表结构": query("PRAGMA table_info(tasks);"),
        "任务操作": [],
    }
    roles = {"环境": "临时用户，测试结束后自动清理", "角色检查": []}
    with TestClient(app) as client:

        def session(name, password, action="register"):
            response = client.post(
                "/api/auth/" + action, json={"username": name, "password": password}
            )
            expect(response.status_code, 200)
            return {"Authorization": "Bearer " + response.json()["token"]}

        def access(label, method, path, auth, expected, **kwargs):
            response = client.request(method, path, headers=auth, **kwargs)
            expect(response.status_code, expected)
            roles["角色检查"].append(
                {
                    "检查": label,
                    "请求": f"{method} {path}",
                    "状态码": response.status_code,
                }
            )
            return response

        # 仅在空白临时数据库中生成两个临时用户，管理员身份在本地赋予。
        editor_secret = secrets.token_urlsafe(18)
        editor = session("test_editor", editor_secret)
        admin = session("test_admin", secrets.token_urlsafe(18))
        query("UPDATE users SET role='admin' WHERE username='test_admin';")
        initial = client.get("/api/state", headers=editor).json()["trips"][0]
        trip_id = int(initial["id"])
        path = f"/api/trips/{trip_id}/tasks"
        post = client.post(path, headers=editor, json={"title": "确认火车票"})
        expect(post.status_code, 200)
        task_id = int(post.json()["id"])
        url = f"{path}/{task_id}"
        select = f"SELECT id, trip_id, title, done FROM tasks WHERE trip_id={trip_id} AND id={task_id};"

        def record(label, response, expected):
            expect(response.status_code, 200)
            result = query(select)
            expect(result, expected)
            info["任务操作"].append(
                {
                    "请求": label,
                    "状态码": response.status_code,
                    "SQL": select,
                    "库内结果": result,
                }
            )

        before = [{"id": task_id, "trip_id": trip_id, "title": "确认火车票", "done": 0}]
        record(f"POST {path}", post, before)
        state = client.get("/api/state", headers=editor)
        expect(post.json() in state.json()["trips"][0]["tasks"], True)
        record("GET /api/state", state, before)
        update = client.patch(
            url, headers=editor, json={"done": True, "title": "确认往返火车票"}
        )
        expect(update.json()["done"], True)
        record(
            f"PATCH {url}",
            update,
            [{**before[0], "title": "确认往返火车票", "done": 1}],
        )
        access("管理员不可删除其他用户的任务", "DELETE", url, admin, 404)
        record(f"DELETE {url}", client.delete(url, headers=editor), [])
        expect(
            post.json()["id"]
            in [
                t["id"]
                for t in client.get("/api/state", headers=editor).json()["trips"][0][
                    "tasks"
                ]
            ],
            False,
        )

        # 通过 CLI 单独执行 SQL，核对每次写入后的持久化状态。
        info["命令行实测"] = []
        for statement, expected in [
            (
                f"INSERT INTO tasks(trip_id,title,done) VALUES ({trip_id},'CLI sample',0);",
                [{"done": 0}],
            ),
            ("UPDATE tasks SET done=1 WHERE title='CLI sample';", [{"done": 1}]),
            ("DELETE FROM tasks WHERE title='CLI sample';", []),
        ]:
            sql = statement + " SELECT done FROM tasks WHERE title='CLI sample';"
            rows = query(sql)
            expect(rows, expected)
            info["命令行实测"].append({"SQL": sql, "结果": rows})

        order = [s["id"] for s in initial["stops"]][::-1]
        response = client.put(
            f"/api/trips/{trip_id}/order", headers=editor, json={"ids": order}
        )
        expect(response.status_code, 200)
        sql = f"SELECT id, position, name FROM stops WHERE trip_id={trip_id} ORDER BY position;"
        positions = query(sql)
        expect([r["id"] for r in positions], order)
        info["站点次序持久化"] = {"提交顺序": order, "SQL": sql, "库内结果": positions}
        info["完整性"] = query("PRAGMA integrity_check;")
        expect(info["完整性"], [{"integrity_check": "ok"}])
        info["外键异常"] = query("PRAGMA foreign_key_check;")
        expect(info["外键异常"], [])

        users = "/api/admin/users"
        access("匿名用户不可读取行程", "GET", "/api/state", {}, 401)
        access("编辑用户不可查看用户列表", "GET", users, editor, 403)
        accounts = access("管理员可浏览角色列表", "GET", users, admin, 200).json()
        ids = {row["role"]: row["id"] for row in accounts}
        subject = f"{users}/{ids['editor']}"
        self_url = f"{users}/{ids['admin']}"
        change = {"role": "viewer"}
        access("编辑用户不可修改角色", "PATCH", subject, editor, 403, json=change)
        access("管理员不可修改自身角色", "PATCH", self_url, admin, 409, json=change)
        access("管理员将编辑用户改为只读", "PATCH", subject, admin, 200, json=change)
        roles["降权后数据库状态"] = query(
            "SELECT role, COUNT(s.user_id) AS active_sessions FROM users u "
            "LEFT JOIN sessions s ON s.user_id=u.id WHERE u.username='test_editor' GROUP BY u.id;"
        )
        expect(roles["降权后数据库状态"], [{"role": "viewer", "active_sessions": 0}])
        access("角色变更使旧会话失效", "GET", "/api/auth/me", editor, 401)
        viewer = session("test_editor", editor_secret, "login")
        access("只读用户可查看行程", "GET", "/api/state", viewer, 200)
        access(
            "只读用户不可添加任务",
            "POST",
            path,
            viewer,
            403,
            json={"title": "被拒绝的任务"},
        )
        access(
            "只读用户不可重排站点",
            "PUT",
            f"/api/trips/{trip_id}/order",
            viewer,
            403,
            json={"ids": order},
        )
        access(
            "管理员恢复编辑权限", "PATCH", subject, admin, 200, json={"role": "editor"}
        )
        access("原只读会话失效", "GET", "/api/state", viewer, 401)
        fresh = session("test_editor", editor_secret, "login")
        access(
            "重新登录后恢复写入", "POST", path, fresh, 200, json={"title": "测试恢复"}
        )
        access("退出登录", "POST", "/api/auth/logout", fresh, 200)
        access("已退出会话不可复用", "GET", "/api/state", fresh, 401)
    return {"02-sqlite.json": info, "04-roles.json": roles}


def main():
    sqlite = shutil.which("sqlite3")
    if not sqlite:
        raise SystemExit("未找到 sqlite3，请将 SQLite 命令行程序加入 PATH。")
    with tempfile.TemporaryDirectory(prefix="xingji-check-") as folder:
        db = Path(folder) / "check.sqlite3"
        with patch.dict(os.environ, {"TRIP_DB": str(db)}):
            reports = run(db, sqlite)
    out = ROOT / "evidence"
    out.mkdir(exist_ok=True)
    for name, report in reports.items():
        (out / name).write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"PASS evidence/{name}")


if __name__ == "__main__":
    main()
