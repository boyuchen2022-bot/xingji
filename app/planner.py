"""公开路线预览。外部服务仅接收 WGS84 坐标，不接收地点名、备注、编号或账号。"""

import itertools
import math
import threading
import time
from collections import OrderedDict
from functools import cache
from typing import Literal

import httpx
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, model_validator

router = APIRouter(prefix="/api", tags=["路线规划"])
SPEED_KMH = {"driving": 30, "walking": 4.5, "cycling": 15}
OSRM = "https://router.project-osrm.org"
Point = tuple[float, float]  # 始终按纬度、经度排列，只有请求 OSRM 时换序。


class Stop(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore", allow_inf_nan=False)
    id: int
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    minutes: int = Field(default=0, ge=0, le=720)


class Plan(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")
    stops: list[Stop] = Field(min_length=2, max_length=10)
    mode: Literal["driving", "walking", "cycling"] = "driving"
    optimize: bool = True
    roundtrip: bool = False
    network: bool = False

    @model_validator(mode="after")
    def distinct_ids(self):
        if len({p.id for p in self.stops}) != len(self.stops):
            raise ValueError("地点编号不得重复。")
        return self


def haversine(a: Point, b: Point) -> float:
    """返回两点球面距离（米）。极近点及跨 180° 经线时也成立。"""
    x, y = math.radians(a[0]), math.radians(b[0])
    z = math.radians(a[1] - b[1])
    h = math.sin((x - y) / 2) ** 2 + math.cos(x) * math.cos(y) * math.sin(z / 2) ** 2
    return 2 * 6_371_008.8 * math.asin(math.sqrt(min(1.0, h)))


def held_karp(seconds: list[list[float]], roundtrip: bool) -> list[int]:
    """有向耗时矩阵上的精确解。首站始终为 0，末站为 n-1 或 0。

    状态 (at, mask) 代表当前点及未访问中间点集合。枚举下一站，
    保存最小耗时及后续顺序。同耗时时优先原列表中靠前的点。
    """
    n = len(seconds)
    end = 0 if roundtrip else n - 1
    middle = range(1, n if roundtrip else n - 1)

    @cache
    def solve(at, mask):
        if not mask:
            return seconds[at][end], (end,)
        candidates = []
        for nxt in middle:
            bit = 1 << nxt
            if mask & bit:
                tail_cost, tail = solve(nxt, mask ^ bit)
                candidates.append((seconds[at][nxt] + tail_cost, (nxt, *tail)))
        return min(candidates)

    _, path = solve(0, sum(1 << i for i in middle))
    return [0, *path]


# FOSSGIS 公共演示服务仅供低频非商业使用，单进程内所有请求共享节流锁。
# https://routing.openstreetmap.de/about.html
# https://project-osrm.org/docs/v5.24.0/api/
_lock = threading.Lock()
_next_call = 0.0
_cache = OrderedDict()


def _fetch(service: str, points: list[Point]) -> dict:
    """仅访问固定域名和受控接口。只缓存坐标查询结果，最多 32 条、15 分钟。"""
    global _next_call
    query = {
        "table": "annotations=duration",
        "route": "overview=full&geometries=geojson&continue_straight=false",
    }[service]
    coords = ";".join(f"{lng:.6f},{lat:.6f}" for lat, lng in points)
    radiuses = ";".join(["1000"] * len(points))
    url = f"{OSRM}/{service}/v1/driving/{coords}?{query}&generate_hints=false&radiuses={radiuses}"
    if not _lock.acquire(timeout=4.0):
        raise TimeoutError("路线服务繁忙")
    try:
        now = time.monotonic()
        while _cache and next(iter(_cache.values()))[0] <= now:
            _cache.popitem(last=False)
        if url in _cache:
            return _cache[url][1]
        if _next_call - now > 1.1:
            raise TimeoutError("暂缓访问")
        time.sleep(max(0.0, _next_call - now))
        _next_call = time.monotonic() + 1.05
        try:
            response = httpx.get(
                url,
                headers={
                    "User-Agent": "XingJiRouteLab/1.0 (educational route planner)"
                },
                follow_redirects=False,
                timeout=httpx.Timeout(4.0, connect=3.0),
            )
            if response.status_code == 429:
                _next_call = time.monotonic() + 60
            response.raise_for_status()
        except httpx.HTTPError:
            _next_call = max(_next_call, time.monotonic() + 10)
            raise
        data = response.json()
        if not isinstance(data, dict) or data.get("code") != "Ok":
            raise ValueError("路网无法连接指定地点")
        _cache[url] = (time.monotonic() + 900, data)
        if len(_cache) > 32:
            _cache.popitem(last=False)
        return data
    finally:
        _lock.release()


def _number(value, low=0, high=1e10):
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError("路网结果缺失或超出范围")
    return value


def _road(points, original, plan):
    order = original
    if plan.optimize and len(points) > (2 if plan.roundtrip else 3):
        table = _fetch("table", points)["durations"]
        if len(table) != len(points) or any(len(row) != len(points) for row in table):
            raise ValueError("路网耗时矩阵不完整")
        times = [[_number(x) for x in row] for row in table]
        order = held_karp(times, plan.roundtrip)
    route = _fetch("route", [points[i] for i in order])["routes"][0]
    geometry = [
        [_number(lat, -90, 90), _number(lng, -180, 180)]
        for lng, lat in route["geometry"]["coordinates"]
    ]
    segments = [
        (_number(leg["distance"]), _number(leg["duration"])) for leg in route["legs"]
    ]
    if len(segments) != len(order) - 1 or len(geometry) < 2:
        raise ValueError("路线几何或路段数量不完整")
    if order == original:
        baseline = sum(sec for _, sec in segments)
    else:
        baseline = sum(times[i][j] for i, j in itertools.pairwise(original))
    return order, geometry, segments, baseline


def _estimate(points, original, plan):
    distances = [[haversine(a, b) for b in points] for a in points]
    times = [
        [meters * 3.6 / SPEED_KMH[plan.mode] for meters in row] for row in distances
    ]
    order = held_karp(times, plan.roundtrip) if plan.optimize else original
    segments = [(distances[i][j], times[i][j]) for i, j in itertools.pairwise(order)]
    baseline = sum(times[i][j] for i, j in itertools.pairwise(original))
    return order, [list(points[i]) for i in order], segments, baseline


def plan_route(payload: dict | Plan) -> dict:
    plan = Plan.model_validate(payload)
    points = [(p.lat, p.lng) for p in plan.stops]
    original = list(range(len(points))) + ([0] if plan.roundtrip else [])
    road = plan.network and plan.mode == "driving"
    message = ""
    if road:
        try:
            result = _road(points, original, plan)
        except (
            httpx.HTTPError,
            TimeoutError,
            KeyError,
            TypeError,
            ValueError,
            IndexError,
        ):
            # 不能混用部分真实路网与球面估计。一次请求中全部路段采用同一来源。
            road = False
            message = "暂时无法获取完整驾车路网。"
    if road:
        message = "按 OSRM 驾车路网规划，不含实时路况。"
    else:
        result = _estimate(points, original, plan)
        speed = SPEED_KMH[plan.mode]
        message += f"按球面直线距离和 {speed} 公里/小时估算，未使用路网，仅供参考。"

    order, geometry, segments, baseline = result
    ids = [plan.stops[i].id for i in order]
    legs = [
        {
            "from_id": a,
            "to_id": b,
            "distance_km": round(meters / 1000, 2),
            "travel_minutes": round(sec / 60, 1),
        }
        for a, b, (meters, sec) in zip(ids, ids[1:], segments)
    ]
    travel = round(sum(sec for _, sec in segments) / 60, 1)
    stay = sum(p.minutes for p in plan.stops)  # 回到出发地不再重复停留
    original_minutes = round(baseline / 60, 1)
    return {
        "source": "osrm" if road else "estimate",
        "mode": plan.mode,
        "network_used": road,
        "optimized": plan.optimize,
        "roundtrip": plan.roundtrip,
        "order": ids,
        "geometry": geometry,
        "distance_km": round(sum(meters for meters, _ in segments) / 1000, 2),
        "travel_minutes": travel,
        "stay_minutes": stay,
        "total_minutes": round(stay + travel, 1),
        "original_minutes": original_minutes,
        "saved_minutes": round(original_minutes - travel, 1),
        "legs": legs,
        "message": message,
        "attribution": "© OpenStreetMap contributors · OSRM"
        if road
        else "Haversine 球面距离估算",
    }


@router.post("/plan", summary="预览多站路线及耗时")
def plan_preview(payload: Plan) -> dict:
    return plan_route(payload)
