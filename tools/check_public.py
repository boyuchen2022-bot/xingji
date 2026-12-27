import datetime
import json
import pathlib
import time

from playwright.sync_api import expect, sync_playwright
from serve import PUBLIC

D = pathlib.Path("evidence")
url = pathlib.Path("data/public_url.txt").read_text().strip()
if not PUBLIC.fullmatch(url):
    raise SystemExit("请先核对行迹的公网入口")
with sync_playwright() as pw:
    b = pw.chromium.launch(args=["--no-proxy-server"])
    p = b.new_page(
        viewport={"width": 1500, "height": 968}, locale="zh-CN", device_scale_factor=1
    )
    p.set_default_timeout(55000)
    failed = []
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)[:120]))
    p.on("requestfailed", lambda r: failed.append(r.url.split("?")[0]))
    start = time.monotonic()
    p.goto(url, wait_until="domcontentloaded")

    def settled():
        expect(p.locator("#metrics [data-act=details]")).to_be_visible(timeout=45000)

    settled()
    t = round(time.monotonic() - start, 2)
    p.locator("[data-act=optimize]").click()
    expect(p.locator("[data-act=original]")).to_be_visible(timeout=40000)
    expect(p.locator("#toast.show")).to_have_count(0, timeout=8000)
    p.wait_for_function(
        "Atlas.pois.size>50 && document.querySelectorAll('.leaflet-tile').length>0 && Array.from(document.querySelectorAll('.leaflet-tile')).every(c=>c.classList.contains('leaflet-tile-loaded'))"
    )
    p.wait_for_timeout(700)
    loc = p.locator
    order = loc("#stops strong").all_text_contents()
    assert len(order) == 6 and order[0] == "上海火车站" and order[-1] == "上海南站"
    measurement = loc("#metrics").inner_text()
    print(measurement, order, t)
    p.screenshot(path=D / "06-public.png", animations="disabled")
    saved = loc("[data-act=apply]").count() > 0
    if saved:
        loc("[data-act=apply]").click()
        loc("[data-act=undo]").wait_for()
        settled()
        assert order == loc("#stops strong").all_text_contents()
        loc("[data-act=undo]").click()
        settled()
        assert loc("#stops strong").all_text_contents()[2] == "静安寺"
    loc("#query").fill("31.226,121.48")
    loc("#matches .match").first.click()
    loc("form[data-form=stop] [name=name]").fill("行迹测试点")
    loc("form[data-form=stop] button[type=submit]").click()
    expect(loc("#stops article")).to_have_count(7)
    settled()
    assert loc("#map .spot").count() == 7
    p.reload(wait_until="domcontentloaded")
    expect(loc("#stops article")).to_have_count(6, timeout=30000)
    assert not errors
    report = {
        "time": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "url": url,
        "browser": "Chromium · 1500 × 968",
        "proxy": False,
        "guest": True,
        "seconds_to_summary": t,
        "order": order,
        "summary": measurement,
        "adopt_and_undo": saved,
        "markers_before_added_reloaded": [6, 7, 6],
        "failed_resources": failed,
        "errors": errors,
    }
    (D / "06-browser.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", "utf8"
    )
    b.close()
