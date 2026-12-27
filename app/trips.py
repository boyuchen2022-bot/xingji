"""行迹的个人行程、站点次序和待办清单。"""

from contextlib import contextmanager
from datetime import date as Date
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from . import core
from .core import ItemId

router = APIRouter(prefix="/api", tags=["旅行计划"])
Writer = Annotated[dict, Depends(core.writer)]
MAX_STOPS = 10
MAX_TASKS = 100


def init():
    with core.connect() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS trips (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                date TEXT,
                note TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS trips_owner ON trips(owner, id);
            CREATE TABLE IF NOT EXISTS stops (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
                position INTEGER NOT NULL CHECK(position >= 0),
                name TEXT NOT NULL,
                lat REAL NOT NULL CHECK(lat BETWEEN -90 AND 90),
                lng REAL NOT NULL CHECK(lng BETWEEN -180 AND 180),
                minutes INTEGER NOT NULL CHECK(minutes BETWEEN 0 AND 720),
                note TEXT NOT NULL,
                UNIQUE(trip_id, position)
            );
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                done INTEGER NOT NULL CHECK(done IN (0, 1))
            );
            CREATE INDEX IF NOT EXISTS tasks_trip ON tasks(trip_id, id);
        """)


class _Input(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, strict=True, allow_inf_nan=False
    )


class TripIn(_Input):
    title: str = Field(min_length=1, max_length=100)
    date: str | None = None
    note: str = Field(default="", max_length=2000)

    @field_validator("date")
    @classmethod
    def check_date(cls, value):
        if value is not None:
            try:
                if Date.fromisoformat(value).isoformat() != value:
                    raise ValueError
            except ValueError:
                raise ValueError("出行日期需为有效的 YYYY-MM-DD 日期") from None
        return value


class StopIn(_Input):
    name: str = Field(min_length=1, max_length=80)
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    minutes: int = Field(default=60, ge=0, le=720)
    note: str = Field(default="", max_length=500)


class TaskIn(_Input):
    title: str = Field(min_length=1, max_length=160)
    done: bool = False


class Items(_Input):
    stops: list[StopIn] = Field(default_factory=list, max_length=MAX_STOPS)
    tasks: list[TaskIn] = Field(default_factory=list, max_length=MAX_TASKS)


class ImportTrip(TripIn, Items):
    @model_validator(mode="before")
    @classmethod
    def ignore_source_ids(cls, value):
        """导入不沿用外部编号。除 id 外的未知字段仍由模型拒绝。"""
        if not isinstance(value, dict):
            return value
        data = value.copy()
        data.pop("id", None)
        for key in ("stops", "tasks"):
            if isinstance(data.get(key), list):
                data[key] = [
                    {k: v for k, v in row.items() if k != "id"}
                    if isinstance(row, dict)
                    else row
                    for row in data[key]
                ]
        return data


class Order(_Input):
    ids: list[Annotated[int, Field(ge=1, le=2**63 - 1)]] = Field(max_length=MAX_STOPS)


def _validated(model, data):
    try:
        return model.model_validate(data).model_dump()
    except ValidationError as exc:
        error = exc.errors(include_input=False)[0]
        field = ".".join(map(str, error["loc"]))
        raise HTTPException(422, f"请检查字段 {field} 的内容与范围") from None


def _trip(db, owner, trip_id):
    row = db.execute(
        "SELECT id, title, date, note FROM trips WHERE owner = ? AND id = ?",
        (owner, trip_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "找不到这条行程")
    stops = db.execute(
        "SELECT id, name, lat, lng, minutes, note FROM stops WHERE trip_id = ? ORDER BY position",
        (trip_id,),
    )
    tasks = db.execute(
        "SELECT id, title, done FROM tasks WHERE trip_id = ? ORDER BY id", (trip_id,)
    )
    return {
        **row,
        "stops": [dict(stop) for stop in stops],
        "tasks": [{**task, "done": bool(task["done"])} for task in tasks],
    }


def _find(rows, item_id):
    for row in rows:
        if row["id"] == item_id:
            return {k: v for k, v in row.items() if k != "id"}
    raise HTTPException(404, "此行程中找不到指定记录")


@contextmanager
def _write(user, trip_id=None):
    """先取得写锁，再核实角色与归属。提交前其他连接无法插入或移动站点。"""
    core.writer(user)
    with core.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute(
            "SELECT 1 FROM users WHERE id = ? AND role IN ('admin','editor')",
            (user["id"],),
        ).fetchone():
            raise HTTPException(403, "此账号没有编辑权限")
        current = _trip(db, user["id"], trip_id) if trip_id is not None else None
        yield db, current


def _add_items(db, trip, data):
    trip_id = trip["id"]
    offset = len(trip["stops"])
    if offset + len(data["stops"]) > MAX_STOPS:
        raise HTTPException(422, f"每条行程最多 {MAX_STOPS} 个站点")
    if len(trip["tasks"]) + len(data["tasks"]) > MAX_TASKS:
        raise HTTPException(422, f"每条行程最多 {MAX_TASKS} 项任务")
    for pos, stop in enumerate(data["stops"], offset):
        cursor = db.execute(
            """
            INSERT INTO stops(trip_id, position, name, lat, lng, minutes, note)
            VALUES (:trip_id, :pos, :name, :lat, :lng, :minutes, :note)
        """,
            {**stop, "trip_id": trip_id, "pos": pos},
        )
        trip["stops"].append({"id": cursor.lastrowid, **stop})
    for task in data["tasks"]:
        cursor = db.execute(
            "INSERT INTO tasks(trip_id, title, done) VALUES (?, ?, ?)",
            (trip_id, task["title"], task["done"]),
        )
        trip["tasks"].append({"id": cursor.lastrowid, **task})
    return trip


def _insert_trip(db, owner, data):
    cursor = db.execute(
        "INSERT INTO trips(owner, title, date, note) VALUES (:owner, :title, :date, :note)",
        {**data, "owner": owner},
    )
    trip = {**data, "id": cursor.lastrowid, "stops": [], "tasks": []}
    return _add_items(db, trip, data)


def import_trip(user: dict, data: dict):
    values = _validated(ImportTrip, data)
    with _write(user) as (db, _):
        return _insert_trip(db, user["id"], values)


def append_items(user: dict, trip_id: int, stops: list[dict], tasks: list[dict]):
    values = _validated(Items, {"stops": stops, "tasks": tasks})
    with _write(user, trip_id) as (db, trip):
        return _add_items(db, trip, values)


@router.get("/state")
def list_state(user: Annotated[dict, Depends(core.current)]):
    with core.connect() as db:
        db.execute("BEGIN")
        ids = db.execute(
            "SELECT id FROM trips WHERE owner = ? ORDER BY id", (user["id"],)
        )
        return {"trips": [_trip(db, user["id"], row["id"]) for row in ids]}


@router.post("/trips")
def create_trip(user: Writer, data: dict):
    return import_trip(user, _validated(TripIn, data))


@router.patch("/trips/{trip_id}")
def patch_trip(user: Writer, trip_id: ItemId, data: dict):
    with _write(user, trip_id) as (db, trip):
        old = {key: trip[key] for key in TripIn.model_fields}
        fields = _validated(TripIn, {**old, **data})
        db.execute(
            "UPDATE trips SET title = :title, date = :date, note = :note WHERE id = :id",
            {**fields, "id": trip_id},
        )
        return {**trip, **fields}


@router.delete("/trips/{trip_id}")
def delete_trip(user: Writer, trip_id: ItemId):
    with _write(user, trip_id) as (db, _):
        db.execute(
            "DELETE FROM trips WHERE id = ? AND owner = ?", (trip_id, user["id"])
        )
    return {"ok": True}


@router.post("/trips/{trip_id}/stops")
def create_stop(user: Writer, trip_id: ItemId, data: dict):
    return append_items(user, trip_id, [data], [])["stops"][-1]


@router.patch("/trips/{trip_id}/stops/{stop_id}")
def patch_stop(user: Writer, trip_id: ItemId, stop_id: ItemId, data: dict):
    with _write(user, trip_id) as (db, trip):
        old = _find(trip["stops"], stop_id)
        fields = _validated(StopIn, {**old, **data})
        db.execute(
            """
            UPDATE stops SET name = :name, lat = :lat, lng = :lng, minutes = :minutes, note = :note
            WHERE trip_id = :trip_id AND id = :id
        """,
            {**fields, "trip_id": trip_id, "id": stop_id},
        )
        return {"id": stop_id, **fields}


def _order(db, trip_id, ids):
    # 临时移到空闲序号区间，避免互换位置时违反 UNIQUE(trip_id, position)。
    db.execute(
        "UPDATE stops SET position = position + ? WHERE trip_id = ?",
        (MAX_STOPS, trip_id),
    )
    db.executemany(
        "UPDATE stops SET position = ? WHERE trip_id = ? AND id = ?",
        [(i, trip_id, stop_id) for i, stop_id in enumerate(ids)],
    )


@router.delete("/trips/{trip_id}/stops/{stop_id}")
def delete_stop(user: Writer, trip_id: ItemId, stop_id: ItemId):
    with _write(user, trip_id) as (db, trip):
        _find(trip["stops"], stop_id)
        db.execute("DELETE FROM stops WHERE trip_id = ? AND id = ?", (trip_id, stop_id))
        _order(db, trip_id, [s["id"] for s in trip["stops"] if s["id"] != stop_id])
    return {"ok": True}


@router.put("/trips/{trip_id}/order")
def update_order(user: Writer, trip_id: ItemId, data: Order):
    return reorder(user, trip_id, data.ids)


def reorder(user: dict, trip_id: int, ids: list[int]):
    ids = _validated(Order, {"ids": ids})["ids"]
    with _write(user, trip_id) as (db, trip):
        by_id = {s["id"]: s for s in trip["stops"]}
        if len(by_id) != len(ids) or set(ids) != set(by_id):
            raise HTTPException(422, "顺序必须包含当前行程的全部站点，每站恰好一次")
        _order(db, trip_id, ids)
        return {**trip, "stops": [by_id[i] for i in ids]}


@router.post("/trips/{trip_id}/tasks")
def create_task(user: Writer, trip_id: ItemId, data: dict):
    return append_items(user, trip_id, [], [data])["tasks"][-1]


@router.patch("/trips/{trip_id}/tasks/{task_id}")
def patch_task(user: Writer, trip_id: ItemId, task_id: ItemId, data: dict):
    with _write(user, trip_id) as (db, trip):
        old = _find(trip["tasks"], task_id)
        fields = _validated(TaskIn, {**old, **data})
        db.execute(
            "UPDATE tasks SET title = ?, done = ? WHERE trip_id = ? AND id = ?",
            (fields["title"], fields["done"], trip_id, task_id),
        )
        return {"id": task_id, **fields}


@router.delete("/trips/{trip_id}/tasks/{task_id}")
def delete_task(user: Writer, trip_id: ItemId, task_id: ItemId):
    with _write(user, trip_id) as (db, trip):
        _find(trip["tasks"], task_id)
        db.execute("DELETE FROM tasks WHERE trip_id = ? AND id = ?", (trip_id, task_id))
    return {"ok": True}


@router.get("/showcase")
def showcase():
    """只生成虚构的旅行安排。地标中心使用 WGS84 纬度、经度，不读取用户数据库。"""
    today = datetime.now(timezone(timedelta(hours=8))).date()
    plans = [
        (
            "上海一日漫游",
            3,
            "从上海站出发，傍晚在上海南站乘车返程。",
            [
                ("上海火车站", 31.251552, 121.450446, 15, "南广场集合"),
                ("外滩", 31.238028, 121.486139, 60, "沿江散步，拍一张合照"),
                ("静安寺", 31.223493, 121.445314, 45, "留意屋檐上的细节"),
                ("豫园", 31.229167, 121.487500, 90, "逛园林，在附近吃午饭"),
                ("武康大楼", 31.206272, 121.433621, 30, "拍下街角的梧桐树"),
                ("上海南站", 31.154425, 121.424160, 20, "取行李，准备返程"),
            ],
            [
                ("确认往返车次", True),
                ("预约豫园门票", False),
                ("给相机充电", False),
                ("带上折叠伞", False),
            ],
        ),
        (
            "杭州湖山漫步",
            10,
            "沿西湖看塔影，午后去灵隐。",
            [
                ("杭州站", 30.2460, 120.1784, 15, "寄存行李"),
                ("雷峰塔", 30.23389, 120.14500, 45, "登高看湖面"),
                ("灵隐寺", 30.242778, 120.096667, 90, "沿溪边步道散步"),
                ("保俶塔", 30.26333, 120.14361, 40, "傍晚看西湖"),
            ],
            [("准备一双轻便的鞋", True), ("查询返程车次", False)],
        ),
        (
            "西安古城寻迹",
            18,
            "从钟鼓楼走进老街，再到大雁塔。",
            [
                ("西安站", 34.27861, 108.95833, 15, "车站南广场见"),
                ("西安钟楼", 34.261, 108.942, 45, "在广场拍全景"),
                ("西安鼓楼", 34.26167, 108.93861, 50, "逛鼓楼和附近街巷"),
                ("大雁塔", 34.219842, 108.959354, 90, "留时间参观寺院"),
            ],
            [("查看钟鼓楼开放时间", False), ("预订住处", False)],
        ),
    ]
    result = []
    stop_id = task_id = 1
    for index, (title, offset, note, stops, tasks) in enumerate(plans, 1):
        result.append(
            {
                "id": index,
                "title": title,
                "date": (today + timedelta(days=offset)).isoformat(),
                "note": note,
                "stops": [
                    {
                        "id": i,
                        "name": name,
                        "lat": lat,
                        "lng": lng,
                        "minutes": minutes,
                        "note": text,
                    }
                    for i, (name, lat, lng, minutes, text) in enumerate(stops, stop_id)
                ],
                "tasks": [
                    {"id": i, "title": text, "done": done}
                    for i, (text, done) in enumerate(tasks, task_id)
                ],
            }
        )
        stop_id += len(stops)
        task_id += len(tasks)
    return {"trips": result}


def insert_samples(db, owner: int, first_only=False):
    plans = showcase()["trips"]
    for plan in plans[:1] if first_only else plans:
        _insert_trip(db, owner, _validated(ImportTrip, plan))
