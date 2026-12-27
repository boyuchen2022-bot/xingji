"""行迹 HTTP 入口。静态资源之外的文件不对外提供。"""

from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from time import monotonic

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "app" / "static"
load_dotenv(ROOT / ".env")

from . import assistant, core, planner, transfer, trips


@asynccontextmanager
async def lifespan(app):
    core.init()
    trips.init()
    yield


app = FastAPI(title="行迹 · 旅行路线规划", version="1.0.0", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1400)
app.include_router(core.router)
app.include_router(trips.router)
app.include_router(planner.router)
app.include_router(assistant.router)
app.include_router(transfer.router)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
_limits = {
    "/api/auth/register": 16,
    "/api/auth/login": 60,
    "/api/chat": 45,
    "/api/import": 16,
    "/api/plan": 110,
}
_hits = defaultdict(deque)


@app.middleware("http")
async def protect(request: Request, call_next):
    path = request.url.path.rstrip("/")
    if request.method in ("POST", "PATCH", "PUT", "DELETE"):
        size = request.headers.get(
            "content-length", "0" if request.method == "DELETE" else ""
        )
        if not size.isdecimal() or len(size) > 10:
            return JSONResponse({"detail": "请求需要 Content-Length"}, 411)
        cap = {"/api/import": 17 * 1024, "/api/chat": 1100}.get(path, 80)
        if int(size) > cap * 1024:
            return JSONResponse({"detail": "上传内容过大"}, 413)
        if path in _limits:
            now, hits = monotonic(), _hits[path]
            while hits and now - hits[0] > 60:
                hits.popleft()
            if len(hits) >= _limits[path]:
                return JSONResponse({"detail": "操作频繁，请一分钟后再试"}, 429)
            hits.append(now)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    if not path.startswith(("/docs", "/redoc")):
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; connect-src 'self' https://tiles.openfreemap.org; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
    return response


@app.exception_handler(RequestValidationError)
async def invalid_input(request, exc):
    error = exc.errors()[0]
    field = str(error["loc"][-1])
    message = {
        "username": "用户名需要 3 到 32 位中文、字母、数字、下划线或短横线",
        "password": "密码需要 8 到 128 位",
    }.get(field, "请检查输入的字段、日期、地点或经纬度")
    return JSONResponse({"detail": message}, 422)


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/health")
def health():
    with core.connect() as db:
        db.execute("SELECT id FROM trips LIMIT 1").fetchone()
    return {"service": "xingji", "status": "ok", "database": "ok"}
