"""运行 python tools/check_ui.py，在本机独立测试服务中验证地图选点和行程持久化。"""

import json
import math
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "evidence"
PORT = 8167
URL = f"http://127.0.0.1:{PORT}"
SIZE = {"width": 1500, "height": 970}


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def wait_ready(child, db):
    opener = build_opener(ProxyHandler({}))
    for _ in range(100):
        require(child.poll() is None, "独立测试服务未能启动")
        try:
            with opener.open(URL + "/api/health", timeout=1) as response:
                ready = json.load(response)
        except OSError:
            time.sleep(0.2)
            continue
        require(
            ready == {"service": "xingji", "database": "ok", "status": "ok"}
            and db.is_file(),
            "未能确认测试服务和临时数据库，停止操作",
        )
        return
    raise TimeoutError("等待本机 8167 测试服务超时")


def pick_point(page):
    """在 Leaflet 地图上进行真实鼠标点击，避开现有标记和控件。"""
    canvas = page.locator("#map")
    expect(canvas).to_be_visible()
    page.locator('#mapTools [data-act="pin"]').click()
    pos = canvas.evaluate("""node => {
        const box = node.getBoundingClientRect();
        for (const [x, y] of [[0.23, 0.35], [0.76, 0.39], [0.28, 0.61], [0.64, 0.5]]) {
            const dx = Math.round(box.width*x), dy = Math.round(box.height*y);
            const target = document.elementFromPoint(box.left+dx,box.top+dy);
            if (target && node.contains(target) &&
                !target.closest('.leaflet-marker-icon,.leaflet-popup,.leaflet-control,button,a')) {
                return {x:dx,y:dy};
            }
        }
        return null;
    }""")
    require(pos is not None, "没有找到可点击的地图区域")
    canvas.click(position=pos)
    expect(page.locator('form[data-form="stop"]')).to_be_visible()
    return pos


def check(db, sqlite):
    def query(sql):
        output = subprocess.run(
            [sqlite, "-batch", "-bail", "-readonly", "-json", db.name, sql],
            cwd=db.parent,
            capture_output=True,
            check=True,
            encoding="utf-8",
            timeout=10,
        ).stdout.strip()
        return json.loads(output) if output else []

    require(query("SELECT id FROM users;") == [], "临时库并非空库，取消验收")
    errors, events, snapshots = [], [], []
    username = "漫游者" + str(1000 + secrets.randbelow(9000))
    password = secrets.token_urlsafe(20)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--no-proxy-server"])
        page = browser.new_page(viewport=SIZE, locale="zh-CN", device_scale_factor=1)
        page.set_default_timeout(12000)
        loc = page.locator
        page.on("pageerror", lambda exc: errors.append(type(exc).__name__))

        def response(reply):
            if reply.url.startswith(URL + "/api/"):
                events.append(
                    [
                        reply.request.method,
                        reply.url.removeprefix(URL).split("?")[0],
                        reply.status,
                    ]
                )

        page.on("response", response)
        signup = page.request.post(
            URL + "/api/auth/register",
            data={"username": username, "password": password},
            max_redirects=0,
        )
        require(signup.status == 200, "临时账号注册失败")
        events.append(["POST", "/api/auth/register", signup.status])
        uid = int(signup.json()["user"]["id"])
        signup.dispose()
        (record,) = query(f"SELECT id FROM trips WHERE owner={uid};")
        trip_id = int(record["id"])
        route = f"/api/trips/{trip_id}/stops"

        def snapshot(action):
            sql = (
                "SELECT id,position,name,lat,lng,minutes FROM stops "
                f"WHERE trip_id={trip_id} ORDER BY position;"
            )
            rows = query(sql)
            snapshots.append({"网页操作": action, "SQL": sql, "sqlite3": rows})
            return rows

        def save(form, method, path):
            with page.expect_response(
                lambda r: r.url == URL + path and r.request.method == method
            ) as event:
                form.locator('button[type="submit"]').click()
            require(event.value.status == 200, f"操作失败 {method} {path}")
            expect(form).not_to_be_visible()
            return event.value

        def settled():
            # 路线计算会重建站点列表，待当前请求结束后再选点或截图。
            expect(loc('#metrics [data-act="details"]')).to_be_visible(timeout=35000)
            expect(loc("#map.leaflet-zoom-anim")).to_have_count(0)

        page.goto(URL, wait_until="domcontentloaded")
        loc('[data-act="login"]').click()
        login = loc('form[data-form="login"]')
        login.locator('input[name="username"]').fill(username)
        login.locator('input[name="password"]').fill(password)
        save(login, "POST", "/api/auth/login")
        expect(loc('#account [data-act="profile"]')).to_contain_text(username)
        stops = loc("#stops .stop")
        expect(stops).to_have_count(6)
        settled()
        original = snapshot("登录后，地图选点前")
        require(len(original) == 6, "注册用户的示例行程应有六站")

        point = pick_point(page)
        form = loc('form[data-form="stop"]')
        name = form.locator('[name="name"]')
        minutes = form.locator('[name="minutes"]')
        coords = {
            k: float(form.locator(f'[name="{k}"]').input_value())
            for k in ("lat", "lng")
        }
        name.fill("街角咖啡馆")
        minutes.fill("30")
        created = save(form, "POST", route).json()
        sid = int(created["id"])
        item = f"{route}/{sid}"
        expect(stops).to_have_count(7)
        expect(stops.last).to_contain_text("街角咖啡馆")
        rows = snapshot("在地图标记街角咖啡馆，停留 30 分钟")
        require(rows[:-1] == original and rows[-1]["id"] == sid, "新增站点次序不正确")
        new = rows[-1]
        require(
            new["name"] == "街角咖啡馆"
            and new["minutes"] == 30
            and new["position"] == 6
            and math.isclose(new["lat"], created["lat"])
            and math.isclose(new["lng"], created["lng"])
            and all(math.isclose(new[k], coords[k]) for k in coords)
            and 30 < new["lat"] < 32
            and 120 < new["lng"] < 123,
            "新增站点与 SQLite 的坐标或停留时间不符",
        )

        def edit():
            settled()
            expect(loc("#map .leaflet-marker-icon.spot")).to_have_count(7)
            row = loc("#stops .stop:last-of-type")
            expect(row).to_have_attribute("data-stop", str(sid))
            row.locator('[data-act^="stop:"]').click()
            expect(form).to_be_visible()

        edit()
        expect(name).to_have_value("街角咖啡馆")
        expect(minutes).to_have_value("30")
        name.fill("梧桐树下咖啡馆")
        minutes.fill("45")
        minutes.blur()
        expect(loc("#toast.show")).to_have_count(0, timeout=6500)
        page.evaluate("document.fonts.ready")
        page.wait_for_timeout(350)
        # 截图不包含登录表单或任何凭据。通过全部断言后再写入 evidence。
        screenshot = page.screenshot(animations="disabled", caret="hide")
        save(form, "PATCH", item)
        expect(stops.last).to_contain_text("梧桐树下咖啡馆")
        rows = snapshot("修改名称并将停留时间改为 45 分钟")
        require(
            rows == [*original, {**new, "name": "梧桐树下咖啡馆", "minutes": 45}],
            "编辑结果与 SQLite 不一致",
        )

        edit()
        expect(name).to_have_value("梧桐树下咖啡馆")
        expect(minutes).to_have_value("45")
        dialogs = []

        def confirm(dialog):
            dialogs.append(dialog.type)
            if dialog.type == "confirm":
                dialog.accept()
            else:
                dialog.dismiss()

        page.once("dialog", confirm)
        with page.expect_response(
            lambda r: r.url == URL + item and r.request.method == "DELETE"
        ) as deletion:
            loc(f'[data-act="deleteStop:{sid}"]').click()
        require(
            dialogs == ["confirm"] and deletion.value.status == 200,
            "删除确认或删除请求失败",
        )
        expect(form).not_to_be_visible()
        expect(stops).to_have_count(6)
        expect(loc(f'#stops [data-stop="{sid}"]')).to_have_count(0)
        require(
            snapshot("确认删除新增地点") == original, "删除后未恢复初始六站及原顺序"
        )
        settled()
        expect(loc("#map .leaflet-marker-icon.spot")).to_have_count(6)

        # 对比采用前后的真实 SQLite 顺序，然后撤销，核实原数据恢复。
        def click(action):
            loc(f'[data-act="{action}"]').first.click()

        click("optimize")
        expect(loc('[data-act="original"]')).to_be_visible(timeout=35000)
        preview = [int(node.get_attribute("data-stop")) for node in stops.all()]
        check_order = f"SELECT id FROM stops WHERE trip_id={trip_id} ORDER BY position"
        original_ids = [r["id"] for r in original]
        require(
            [r["id"] for r in query(check_order)] == original_ids, "预览不应修改顺序"
        )
        if preview != original_ids:
            click("apply")
            expect(loc('[data-act="undo"]')).to_be_visible(timeout=35000)
            require(
                [r["id"] for r in query(check_order)] == preview, "未能保存推荐顺序"
            )
            settled()
            click("undo")
            settled()
            expect(loc('[data-act="optimize"]')).to_be_visible(timeout=35000)
            require(
                [r["id"] for r in query(check_order)] == original_ids, "未能撤销排序"
            )
        else:
            click("original")
            settled()
        click("mode:walking")
        expect(loc("#metrics")).to_contain_text("直线估算")
        loc("#loop").check()
        expect(loc("#stops")).to_contain_text("回起点")
        click("mode:driving")
        loc("#loop").uncheck()
        settled()
        click("chat")
        loc('select[name="provider"]').select_option("auto")
        dialog = loc('form[data-form="accChat"]')
        dialog.locator('[name="message"]').fill("提取待办")
        dialog.locator('[type="file"]').set_input_files(ROOT / "examples" / "tasks.txt")
        with page.expect_response(
            lambda r: r.url == URL + "/api/chat", timeout=50000
        ) as chat:
            dialog.locator('button[type="submit"]').click()
        detected = chat.value.json()["provider"]
        expect(loc("#acc-review")).to_be_visible()
        expect(loc("#acc-feed")).to_contain_text("添加 2 条待办")
        count_sql = f"SELECT count(*) as total FROM tasks WHERE trip_id={trip_id}"
        require(query(count_sql)[0]["total"] == 4, "附件预览不应写入")
        expect(loc("#toast.show")).to_have_count(0, timeout=6500)
        chatshot = page.screenshot(animations="disabled", caret="hide")
        click("accConfirm")
        expect(loc("#acc-feed")).to_contain_text("已向")
        require(query(count_sql)[0]["total"] == 6, "确认后任务数量不正确")
        click("close")
        click("tasks")
        expect(loc(".todoRow")).to_have_count(6)
        expect(loc(".todo")).to_contain_text("下载离线地图")
        click("files")
        with page.expect_download() as download:
            click("accExport")
        copy = json.loads(download.value.path().read_text("utf-8-sig"))
        require(
            len(copy["stops"]) == 6 and len(copy["tasks"]) == 6, "导出文件记录数量不符"
        )
        upload = loc('form[data-form="accImport"]')
        upload.locator('[type="file"]').set_input_files(ROOT / "examples" / "trip.json")
        save(upload, "POST", "/api/import")
        expect(loc("h1")).to_have_text("南京老城漫步")
        expect(stops).to_have_count(3)
        click("profile")
        click("accLogout")
        expect(loc('#account [data-act="login"]')).to_be_visible()
        browser.close()

    require(not errors, "浏览器脚本发生异常")
    require(all(status == 200 for _, _, status in events), "网页接口有失败请求")
    report = {
        "环境": "Playwright Chromium + Uvicorn 127.0.0.1:8167 + 独立临时 SQLite",
        "浏览器尺寸": SIZE,
        "地图点击位置（相对地图左上角，像素）": point,
        "地图自动填入坐标": coords,
        "页面与数据库": snapshots,
        "删除确认": dialogs,
        "浏览器错误": errors,
        "顺序预览": preview,
        "顺序采用与撤销": preview != original_ids,
        "附件识别": detected,
        "清单确认前后": [4, 6],
        "导出后读回": [len(copy["stops"]), len(copy["tasks"])],
        "导入行程": "南京老城漫步",
        "请求": events,
    }
    OUT.mkdir(exist_ok=True)
    (OUT / "05-pin.png").write_bytes(screenshot)
    (OUT / "05-assistant.png").write_bytes(chatshot)
    (OUT / "05-ui.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("UI PASS", len(events), "requests", len(snapshots), "SQLite snapshots")


def main():
    sqlite = shutil.which("sqlite3")
    if not sqlite:
        raise SystemExit("未找到 sqlite3 命令行工具。")
    with socket.socket() as probe:
        if os.name == "nt":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            probe.bind(("127.0.0.1", PORT))
        except OSError:
            raise SystemExit("8167 已被其他程序占用，未发送任何测试请求。") from None
    with tempfile.TemporaryDirectory(prefix="xingji-ui-") as folder:
        db = Path(folder) / "ui.sqlite3"
        child = subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(PORT),
                "--no-proxy-headers",
                "--no-access-log",
                "--log-level",
                "warning",
            ],
            cwd=ROOT,
            env={
                **os.environ,
                "TRIP_DB": str(db),
                "CLOUD_API_KEY": "",
                "CLOUD_BASE_URL": "",
                "PYTHONUTF8": "1",
            },
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            wait_ready(child, db)
            check(db, sqlite)
        finally:
            if child.poll() is None:
                child.terminate()
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


if __name__ == "__main__":
    main()
