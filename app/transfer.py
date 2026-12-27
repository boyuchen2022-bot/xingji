"""每份 CSV 或 JSON 描述一条行程，导入时始终分配新编号。"""

import csv
import io
import json
import math
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from . import core, trips

router = APIRouter(prefix="/api", tags=["行程文件"])
TripId = Annotated[int, Query(gt=0, le=2**63 - 1)]
CSV_FIELDS = {
    "类型": "type",
    "地点": "name",
    "名称": "name",
    "地点名称": "name",
    "纬度": "lat",
    "经度": "lng",
    "停留分钟": "minutes",
    "停留时间": "minutes",
    "备注": "note",
    "已完成": "done",
}
BOOL = {
    "true": True,
    "false": False,
    "1": True,
    "0": False,
    "是": True,
    "否": False,
    "": False,
}


def owned_trip(user: dict, trip_id: int) -> dict:
    for trip in trips.list_state(user)["trips"]:
        if trip["id"] == trip_id:
            return trip
    raise HTTPException(404, "找不到此行程，请刷新后重试。")


def read_text(file: UploadFile, limit: int) -> str:
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"文件不能超过 {limit // 1024} KB。")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(422, "请将文件另存为 UTF-8 编码。") from exc
    if not text.strip() or "\x00" in text:
        raise HTTPException(422, "文件为空或含有无效字符。")
    return text


def _csv_trip(text: str, title: str) -> dict:
    reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    keys = [CSV_FIELDS.get(k.strip(), k.strip()) for k in reader.fieldnames or []]
    if (
        "name" not in keys
        or len(set(keys)) != len(keys)
        or set(keys) - set(CSV_FIELDS.values())
    ):
        raise ValueError("请使用示例 CSV 表头，名称列必填，且列名不能重复。")
    reader.fieldnames = keys
    stops, tasks = [], []
    for n, row in enumerate(reader, 2):
        if None in row or None in row.values():
            raise ValueError(f"CSV 第 {n} 行的列数与表头不匹配。")
        values = {k: v.strip() for k, v in row.items() if v.strip()}
        name = values.pop("name", "")
        kind = values.pop("type", "地点").lower()
        if kind in ("任务", "待办", "task"):
            done = values.pop("done", "").lower()
            if done not in BOOL or values:
                raise ValueError(f"第 {n} 行任务只需填写名称和已完成（是或否）。")
            tasks.append({"title": name, "done": BOOL[done]})
        elif kind in ("地点", "站点", "stop"):
            try:
                lat, lng = float(values.pop("lat")), float(values.pop("lng"))
                minutes = int(values.pop("minutes", "60"))
            except (KeyError, ValueError, OverflowError) as exc:
                raise ValueError(f"第 {n} 行请填写经纬度和整数分钟。") from exc
            if "done" in values or not (math.isfinite(lat) and math.isfinite(lng)):
                raise ValueError(f"第 {n} 行地点格式不正确。")
            stops.append(
                {"name": name, "lat": lat, "lng": lng, "minutes": minutes, **values}
            )
        else:
            raise ValueError(f"第 {n} 行类型只能填写地点或任务。")
        if len(stops) > 10 or len(tasks) > 100:
            raise ValueError("每条行程最多 10 个地点和 100 条任务。")
    if not (stops or tasks):
        raise ValueError("CSV 中没有地点或任务。")
    return {"title": title, "stops": stops, "tasks": tasks}


def read_trip(file: UploadFile) -> dict:
    path = Path(file.filename or "")
    suffix = path.suffix.lower()
    if suffix not in {".csv", ".json"}:
        raise HTTPException(415, "请上传 CSV 或 JSON 行程文件。")
    text = read_text(file, 1024 * 1024)
    try:
        data = _csv_trip(text, path.stem) if suffix == ".csv" else json.loads(text)
        return trips.ImportTrip.model_validate(data).model_dump()
    except ValidationError as exc:
        error = exc.errors(include_input=False)[0]
        location = ".".join(map(str, error["loc"])) or "行程"
        raise HTTPException(422, f"请检查 {location} 的格式或取值范围。") from exc
    except (csv.Error, json.JSONDecodeError, RecursionError) as exc:
        raise HTTPException(422, "文件格式不正确，请检查引号和分隔符。") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def import_new(user: dict, data: dict) -> dict:
    trip = trips.import_trip(user, data)
    message = f"已新建「{trip['title']}」，导入 {len(trip['stops'])} 个地点、{len(trip['tasks'])} 条任务。"
    return {"message": message, "trip_id": trip["id"]}


@router.post("/import")
def import_file(file: UploadFile, user: Annotated[dict, Depends(core.writer)]):
    return import_new(user, read_trip(file))


@router.get("/export")
def export_file(trip_id: TripId, user: Annotated[dict, Depends(core.current)]):
    # 同一模型用于导入与导出，移除账户信息和本地数据库编号。
    data = trips.ImportTrip.model_validate(owned_trip(user, trip_id)).model_dump(
        mode="json"
    )
    return JSONResponse(
        data,
        headers={
            "Content-Disposition": f'attachment; filename="xingji-{trip_id}.json"',
            "Cache-Control": "no-store",
        },
    )
