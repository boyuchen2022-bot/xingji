"""单次上海公开地标验收。仅手工运行，默认测试集不访问公网。"""

import json
import sys
from datetime import UTC, datetime
from itertools import pairwise, permutations
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import planner

# 与示例行程相同，编号仅用于本地显示。外部请求只携带坐标和路由选项。
SHANGHAI = [
    ("上海火车站", 31.251552, 121.450446, 15),
    ("外滩", 31.238028, 121.486139, 60),
    ("静安寺", 31.223493, 121.445314, 45),
    ("豫园", 31.229167, 121.487500, 90),
    ("武康大楼", 31.206272, 121.433621, 30),
    ("上海南站", 31.154425, 121.424160, 20),
]


def main():
    app = FastAPI()
    app.include_router(planner.router)
    stops = [
        {"id": i, "lat": lat, "lng": lng, "minutes": minutes}
        for i, (_, lat, lng, minutes) in enumerate(SHANGHAI, 1)
    ]
    options = {"stops": stops, "mode": "driving", "optimize": True, "roundtrip": False}
    calls = []
    get = planner.httpx.get

    def record_request(url, **kwargs):
        response = get(url, **kwargs)
        calls.append(
            {
                "service": response.url.path.split("/")[1],
                "status": response.status_code,
                "code": response.json()["code"],
                "elapsed_ms": round(response.elapsed.total_seconds() * 1000),
            }
        )
        return response

    def preview(client, network):
        response = client.post("/api/plan", json={**options, "network": network})
        response.raise_for_status()
        result = response.json()
        result["geometry_points"] = len(result.pop("geometry"))
        result["locations"] = [SHANGHAI[i - 1][0] for i in result["order"]]
        return result

    with TestClient(app) as client, patch.object(planner.httpx, "get", record_request):
        online = preview(client, True)
        if online["source"] != "osrm":
            raise SystemExit(f"此次未取得完整路网，保留原验收记录。{calls}")
        offline = preview(client, False)
        cached = preview(client, True)
        assert online == cached and len(calls) == 2
        assert online["geometry_points"] > len(stops)
        assert offline["source"] == "estimate" and offline["geometry_points"] == len(
            stops
        )
        assert online["stay_minutes"] == offline["stay_minutes"] == 260
        # 利用进程中已有的有向矩阵，独立穷举 4! 条固定首尾的路径。
        matrix = planner._fetch("table", [(p["lat"], p["lng"]) for p in stops])[
            "durations"
        ]
        assert len(calls) == 2
        orders = [(0, *middle, 5) for middle in permutations(range(1, 5))]
        cost = lambda path: sum(matrix[i][j] for i, j in pairwise(path))
        best = min(orders, key=cost)
        assert [i + 1 for i in best] == online["order"]
        assert abs(round(cost(best) / 60, 1) - online["travel_minutes"]) <= 0.1
    report = {
        "checked_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "endpoint": "POST /api/plan",
        "city": "上海",
        "input_order": [s[0] for s in SHANGHAI],
        "provider": planner.OSRM,
        "observed_requests": calls,
        "checks": {
            "fixed_endpoints_permutations": len(orders),
            "minimum_seconds": round(cost(best), 1),
            "matches_exhaustive_search": True,
            "additional_calls_on_repeat": 0,
            "additional_calls_offline": 0,
        },
        "online": online,
        "offline": offline,
        "sources": [
            "https://www.openstreetmap.org/copyright",
            "https://www.openstreetmap.org/fixthemap",
            "https://routing.openstreetmap.de/about.html",
            "https://project-osrm.org/docs/v5.24.0/api/",
        ],
    }
    output = ROOT / "evidence" / "02-route.json"
    output.parent.mkdir(exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(output)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
