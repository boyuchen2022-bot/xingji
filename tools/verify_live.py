"""运行 python tools/verify_live.py 验收行迹公网演示。仅使用本次新建的随机测试账号。"""

import hashlib
import http.client
import itertools
import json
import os
import re
import secrets
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from urllib.parse import urlsplit

if __package__:
    from .serve import LOCAL, PUBLIC, ROOT, URL, fetch
else:
    from serve import LOCAL, PUBLIC, ROOT, URL, fetch

EVIDENCE = ROOT / "evidence" / "06-live.json"
NETWORK_ERRORS = (OSError, ValueError, http.client.HTTPException)


def require(condition):
    if not condition:
        raise ValueError("检查结果与预期不符")


def region():
    """只保留出口地区码，不记录 IP 或原始内容。"""
    for source in ("https://www.cloudflare.com", "https://speed.cloudflare.com"):
        try:
            status, body = fetch(source, "/cdn-cgi/trace", timeout=8, maximum=4096)
        except NETWORK_ERRORS:
            continue
        code = re.search(rb"(?m)^loc=([A-Z]{2})\r?$", body)
        if status == 200 and code:
            return code[1].decode("ascii")
    return "unknown"


def request(base, path, method="GET", payload=None, token=None):
    """http.client 直接连接目标，不使用代理、不跟随重定向，HTTPS 默认验证证书。"""
    target = urlsplit(base)
    protocol = (
        http.client.HTTPSConnection
        if target.scheme == "https"
        else http.client.HTTPConnection
    )
    conn = protocol(
        target.hostname, target.port, timeout=35 if path == "/api/plan" else 16
    )
    headers = {"User-Agent": "Xingji-Check/1.0", "Cache-Control": "no-cache"}
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        conn.request(method, path, body=body, headers=headers)
        reply = conn.getresponse()
        data = reply.read(4 * 1024 * 1024 + 1)
        require(len(data) <= 4 * 1024 * 1024)
        return reply.status, data
    finally:
        conn.close()


class Check:
    def __init__(self, base, report):
        self.base = base
        self.report = report

    def call(
        self, path, method="GET", payload=None, token=None, expected=200, compare=False
    ):
        label = (
            re.sub(r"/[0-9]+(?=/|$)", "/{id}", path)
            if path.startswith("/api/")
            else path
        )
        check = {"request": method + " " + label, "expected": expected}
        self.report["checks"].append(check)
        # 有副作用的写请求绝不自动重放。
        attempts = 3 if method == "GET" else 1
        for attempt in range(1, attempts + 1):
            start = time.monotonic()
            try:
                status, data = request(self.base, path, method, payload, token)
            except NETWORK_ERRORS:
                if attempt == attempts:
                    raise
            else:
                if status not in (502, 503, 504) or attempt == attempts:
                    break
            time.sleep(1)
        check.update(
            status=status, seconds=round(time.monotonic() - start, 3), attempts=attempt
        )
        require(status == expected)
        if compare:
            local_status, local = fetch(LOCAL, path, timeout=5)
            check["same_as_local"] = (
                status == local_status and bool(local) and data == local
            )
            require(check["same_as_local"])
        return data

    def api(self, *args, **kwargs):
        return json.loads(self.call(*args, **kwargs))

    def public(self):
        health = self.api("/api/health", compare=True)
        require(health == {"service": "xingji", "status": "ok", "database": "ok"})
        self.report["health"] = health
        home = self.call("/", compare=True).decode("utf-8")
        require("行迹" in home)
        assets = set(
            re.findall(r"""(?:src|href)\s*=\s*["'](/static/[\w./?=&-]+)["']""", home)
        )
        require(assets)
        assets.update(f"/static/spots/{i}.svg" for i in range(1, 7))
        assets.add("/static/atlas/12-3430-1673.pbf")
        for asset in sorted(assets):
            self.call(asset, compare=True)
        self.report["verified_static_files"] = len(assets)

        trips = self.api("/api/showcase")["trips"]
        counts = [len(t["stops"]) for t in trips]
        require(counts == [6, 4, 4] and trips[0]["title"] == "上海一日漫游")
        self.report["showcase"] = {"trips": len(trips), "stops": counts}
        for path in ("/api/auth/me", "/api/state", "/api/admin/users"):
            self.call(path, expected=401)
        self.call("/api/trips", "POST", {"title": "匿名写入应被拒绝"}, expected=401)

        stops = [
            {k: s[k] for k in ("id", "lat", "lng", "minutes")}
            for s in trips[0]["stops"]
        ]
        plan = self.api(
            "/api/plan",
            "POST",
            {
                "stops": stops,
                "mode": "driving",
                "network": True,
                "optimize": True,
                "roundtrip": False,
            },
        )
        order, original = plan["order"], [s["id"] for s in stops]
        require(
            plan["optimized"] and plan["mode"] == "driving" and not plan["roundtrip"]
        )
        require(
            sorted(order) == sorted(original)
            and order[0] == original[0]
            and order[-1] == original[-1]
        )
        require(len(plan["legs"]) == len(order) - 1 and len(plan["geometry"]) >= 2)
        require(
            [[leg["from_id"], leg["to_id"]] for leg in plan["legs"]]
            == [list(pair) for pair in itertools.pairwise(order)]
        )
        require(
            plan["source"] in ("osrm", "estimate")
            and plan["network_used"] == (plan["source"] == "osrm")
        )
        require(
            plan["distance_km"] > 0
            and plan["stay_minutes"] == sum(s["minutes"] for s in stops)
        )
        self.report["driving"] = {
            k: plan[k]
            for k in (
                "mode",
                "source",
                "network_used",
                "optimized",
                "order",
                "distance_km",
                "original_minutes",
                "travel_minutes",
                "saved_minutes",
                "stay_minutes",
                "total_minutes",
            )
        }
        self.report["driving"]["geometry_points"] = len(plan["geometry"])

    def member(self, db):
        # 只在本机库能核实账号归属时执行写入。账号和密码均在本次运行中随机生成。
        name = "live_" + secrets.token_hex(12)
        credentials = {"username": name, "password": secrets.token_urlsafe(24)}
        require(
            db.execute("SELECT 1 FROM users WHERE username=?", (name,)).fetchone()
            is None
        )
        self.report["test_account_removed"] = False
        identity = None
        try:
            result = self.api("/api/auth/register", "POST", credentials)
            identity = confirm_identity(db, name, result)
            token = result["token"]
            require(self.api("/api/auth/me", token=token) == result["user"])
            self.call("/api/admin/users", token=token, expected=403)
            state = self.api("/api/state", token=token)
            require(
                len(state["trips"]) == 1
                and state["trips"][0]["title"] == "上海一日漫游"
            )
            trip_id = int(state["trips"][0]["id"])
            path = f"/api/trips/{trip_id}/tasks"
            task = self.api(path, "POST", {"title": "检查出发时间"}, token)
            task_url = f"{path}/{int(task['id'])}"
            require(task["done"] is False)
            changed = self.api(task_url, "PATCH", {"done": True}, token)
            require(changed == {**task, "done": True})
            require(changed in self.api("/api/state", token=token)["trips"][0]["tasks"])
            require(self.api(task_url, "DELETE", token=token)["ok"])
            require(self.api("/api/state", token=token) == state)
            self.call("/api/auth/logout", "POST", token=token)
            self.call("/api/auth/me", token=token, expected=401)
            self.report["member_checks_passed"] = True
        finally:
            # 注册响应超时时只用本次生成的密码从本机恢复身份。无法证明归属就不删除。
            if identity is None:
                status, raw = request(LOCAL, "/api/auth/login", "POST", credentials)
                if status == 200:
                    identity = confirm_identity(db, name, json.loads(raw))
            if identity is not None:
                with db:
                    deleted = db.execute(
                        "DELETE FROM users WHERE id=? AND username=? COLLATE BINARY AND role='editor'",
                        (identity, name),
                    )
                    require(deleted.rowcount == 1)
                    require(
                        db.execute(
                            "SELECT 1 FROM trips WHERE owner=?", (identity,)
                        ).fetchone()
                        is None
                    )
                    require(
                        db.execute(
                            "SELECT 1 FROM sessions WHERE user_id=?", (identity,)
                        ).fetchone()
                        is None
                    )
                self.report["test_account_removed"] = True
            elif (
                db.execute("SELECT 1 FROM users WHERE username=?", (name,)).fetchone()
                is None
            ):
                self.report["test_account_removed"] = True


def confirm_identity(db, name, result):
    user = result["user"]
    require(
        user["username"] == name
        and user["role"] == "editor"
        and type(user["id"]) is int
    )
    digest = hashlib.sha256(result["token"].encode()).hexdigest()
    match = db.execute(
        """
        SELECT u.id FROM users u JOIN sessions s ON s.user_id=u.id
        WHERE u.id=? AND u.username=? COLLATE BINARY AND u.role='editor' AND s.token_hash=?
    """,
        (user["id"], name, digest),
    ).fetchone()
    require(match is not None)
    return match[0]


def main():
    try:
        base = URL.read_text("utf-8").strip()
    except OSError:
        raise SystemExit("未找到 data/public_url.txt，请先确认公网状态。") from None
    if not PUBLIC.fullmatch(base):
        raise SystemExit("公网地址格式无效。")
    report = {
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "site": base,
        "proxies": False,
        "TLS_verify": True,
        "redirects": False,
        "method": "直连 HTTPS，对比本机首页、健康响应和静态资源，验证匿名驾车规划与临时账号的任务读写。地区为本次出口，耗时为最后一次请求的秒数。",
        "checks": [],
    }
    check = Check(base, report)
    with ThreadPoolExecutor(max_workers=1) as worker:
        location = worker.submit(region)
        try:
            check.public()
            report["public_checks_passed"] = True
            # mode=rw 禁止意外创建新数据库。自定义路径需与托管器使用的 TRIP_DB 一致。
            path = (ROOT / (os.getenv("TRIP_DB") or "data/trip.sqlite3")).resolve()
            with closing(
                sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=10)
            ) as db:
                db.execute("PRAGMA foreign_keys=ON")
                check.member(db)
        except (*NETWORK_ERRORS, KeyError, TypeError, IndexError, sqlite3.Error) as exc:
            report["error_type"] = type(exc).__name__
            report["last_request"] = (
                report["checks"][-1]["request"] if report["checks"] else None
            )
        report["region_from_trace"] = location.result()
    report["cn_verified"] = report["region_from_trace"] == "CN" and report.get(
        "public_checks_passed", False
    )
    EVIDENCE.parent.mkdir(exist_ok=True)
    EVIDENCE.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        "出口地区",
        report["region_from_trace"],
        "核验结果已保存至 evidence/06-live.json",
    )
    if "error_type" in report:
        raise SystemExit("检查未完成，请查看记录中的失败步骤和账号清理状态。")
    if not report["cn_verified"]:
        raise SystemExit("公网核验通过，但本次出口未确认为 CN。")
    print("CN 出口核验通过。驾车规划数据来源", report["driving"]["source"])


if __name__ == "__main__":
    main()
