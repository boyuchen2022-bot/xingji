"""算法、匿名接口和网络边界测试。全部使用虚构数据，不发出公网请求。"""

import random
import unittest
from collections import OrderedDict
from itertools import pairwise, permutations
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import planner


class PlannerTest(unittest.TestCase):
    def setUp(self):
        self.stops = [
            {"id": i * 10, "lat": 0, "lng": lng, "minutes": 10, "name": "仅供界面显示"}
            for i, lng in enumerate([0, 0.03, 0.01, 0.04], 1)
        ]
        self.params = {"stops": self.stops, "network": True, "optimize": True}
        self.http = patch.object(
            planner.httpx, "get", side_effect=AssertionError("禁止真实请求")
        )
        self.get = self.http.start()
        self.addCleanup(self.http.stop)
        cache = patch.multiple(planner, _cache=OrderedDict(), _next_call=0.0)
        cache.start()
        self.addCleanup(cache.stop)

    def test_exact_for_directed_costs(self):
        rng = random.Random(2026)
        for n in range(2, 9):
            costs = [
                [rng.randrange(1, 500) if i != j else 0 for j in range(n)]
                for i in range(n)
            ]
            for loop in (False, True):
                paths = (
                    [0, *m, 0 if loop else n - 1]
                    for m in permutations(range(1, n if loop else n - 1))
                )
                expected = min(
                    paths, key=lambda p: sum(costs[i][j] for i, j in pairwise(p))
                )
                self.assertEqual(planner.held_karp(costs, loop), expected)

    def test_ten_points_ties_keep_original_order(self):
        costs = [[0.0] * 10 for _ in range(10)]
        self.assertEqual(planner.held_karp(costs, False), list(range(10)))
        self.assertEqual(planner.held_karp(costs, True), list(range(10)) + [0])

    def test_haversine_dateline_and_coincident_stops(self):
        self.assertAlmostEqual(
            planner.haversine((0, 179), (0, -179)), 222390.16, places=1
        )
        self.assertEqual(planner.haversine((23, 42), (23, 42)), 0)

    def test_offline_ignores_personal_data(self):
        result = planner.plan_route({"stops": self.stops})
        self.assertEqual(result["order"], [10, 30, 20, 40])
        self.assertEqual(result["source"], "estimate")
        self.assertEqual(result["geometry"][1], [0, 0.01])
        self.assertEqual(result["stay_minutes"], 40)
        self.assertEqual(result["distance_km"], 4.45)
        self.assertGreater(result["saved_minutes"], 0)
        self.assertNotIn("仅供界面显示", str(result))
        self.get.assert_not_called()

    def test_roundtrip_counts_first_stay_once(self):
        result = planner.plan_route(
            {
                "stops": self.stops,
                "network": False,
                "optimize": False,
                "roundtrip": True,
            }
        )
        self.assertEqual(result["order"], [10, 20, 30, 40, 10])
        self.assertEqual(result["legs"][-1]["to_id"], 10)
        self.assertEqual(result["saved_minutes"], 0)
        self.assertEqual(result["total_minutes"], 40 + result["travel_minutes"])

    def test_walk_bike_never_leave_process(self):
        walk = planner.plan_route({**self.params, "mode": "walking"})
        bike = planner.plan_route({**self.params, "mode": "cycling"})
        self.assertEqual(walk["distance_km"], bike["distance_km"])
        self.assertGreater(walk["travel_minutes"], bike["travel_minutes"])
        self.assertIn("估算", walk["message"])
        self.get.assert_not_called()

    def test_validation_and_anonymous_preview(self):
        app = FastAPI()
        app.include_router(planner.router)
        with TestClient(app) as client:
            self.assertEqual(
                client.post("/api/plan", json={"stops": self.stops}).status_code, 200
            )
            for invalid in [
                {"stops": []},
                {"stops": self.stops[:1]},
                {"stops": self.stops * 3},
                {"mode": "bike"},
                {"network": "false"},
                {"optimize": 1},
                *(
                    {"stops": [self.stops[0], dict(self.stops[1], **bad)]}
                    for bad in [
                        {"id": 10},
                        {"id": True},
                        {"minutes": -1},
                        {"minutes": 721},
                        {"lat": 91},
                        {"lng": -181},
                        {"lat": "10"},
                        {"lng": None},
                    ]
                ),
            ]:
                with self.subTest(invalid=invalid):
                    r = client.post("/api/plan", json={**self.params, **invalid})
                    self.assertEqual(r.status_code, 422)
        self.get.assert_not_called()

    @staticmethod
    def reply(data, status=200):
        req = httpx.Request("GET", "https://router.project-osrm.org")
        return httpx.Response(status, json=data, request=req)

    def test_realistic_api_order_coordinate_swap_rate_and_cache(self):
        table = {
            "code": "Ok",
            "durations": [
                [0, 90, 60, 90],
                [120, 0, 90, 60],
                [120, 60, 0, 90],
                [130, 150, 170, 0],
            ],
        }
        route = {
            "code": "Ok",
            "routes": [
                {
                    "geometry": {
                        "coordinates": [
                            [0, 0],
                            [0.01, 0.0001],
                            [0.02, 0],
                            [0.03, 0],
                            [0.04, 0],
                        ]
                    },
                    "legs": [{"duration": 60, "distance": 1000}] * 3,
                }
            ],
        }
        self.get.side_effect = [self.reply(table), self.reply(route)]
        with patch.object(planner.time, "sleep") as wait:
            result = planner.plan_route({**self.params, "url": "https://example.com"})
            self.assertTrue(any(call.args[0] > 0.95 for call in wait.call_args_list))
        self.assertEqual(result["source"], "osrm")
        self.assertEqual(result["order"], [10, 30, 20, 40])
        self.assertEqual(result["geometry"][1], [0.0001, 0.01])
        self.assertEqual(result["travel_minutes"], 3)
        self.assertEqual(result["saved_minutes"], 1.5)
        self.assertEqual(self.get.call_count, 2)
        for call in self.get.call_args_list:
            self.assertTrue(call.args[0].startswith("https://router.project-osrm.org/"))
            self.assertNotIn("仅供界面显示", call.args[0])
            self.assertFalse(call.kwargs["follow_redirects"])
        self.stops[1]["minutes"] = 31
        again = planner.plan_route(self.params)
        self.assertEqual(again["stay_minutes"], 61)
        self.assertEqual(self.get.call_count, 2)

    def test_network_error_and_unreachable_pairs(self):
        for bad in [
            httpx.ReadTimeout("offline"),
            {"code": "Ok", "durations": [[None] * 4] * 4},
            {"code": "Ok", "durations": []},
            {"code": "NoRoute"},
        ]:
            with (
                self.subTest(bad=bad),
                patch.object(planner, "_fetch", side_effect=[bad]),
            ):
                result = planner.plan_route(self.params)
                self.assertFalse(result["network_used"])
                self.assertIn("估算", result["message"])
                self.assertEqual(len(result["geometry"]), 4)

    def test_rate_limit_backoff_on_http_429(self):
        self.get.side_effect = [self.reply({"code": "TooManyRequests"}, status=429)]
        for _ in range(2):
            self.assertEqual(planner.plan_route(self.params)["source"], "estimate")
        self.assertEqual(self.get.call_count, 1)


if __name__ == "__main__":
    unittest.main()
