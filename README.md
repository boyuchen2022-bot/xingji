# 行迹 · 旅行路线规划

在地图上标记想去的地方，按照交通耗时规划游览顺序，管理行前清单。基于 FastAPI、Python 3.11、SQLite、Leaflet 和原生 JavaScript 开发。

## 安装和启动

在项目根目录打开 PowerShell。使用以下命令创建独立环境。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8166
```

浏览器打开[本机主页](http://127.0.0.1:8166/)或[接口文档](http://127.0.0.1:8166/docs)。按需复制 `.env.example` 为 `.env` 进行本地配置。

## 目录

- `app/` 放置 FastAPI 入口、数据访问、路线规划和行程助手。
- `app/static/` 保存页面、样式、地图和前端库。
- `examples/` 提供示例文件，`tests/` 保存自动化测试。
- `tools/` 包含复核和部署脚本，`evidence/` 放置脱敏证据。
- `data/` 为本机运行目录，凭据和数据库不提交。

## 开发阶段

1. 创建应用、配置依赖、验证主页和 [健康检查](evidence/01-health.json)。


2. 创建 SQLite 表、个人行程、地点、顺序、待办和路线接口。通过 [数据库命令行比对](evidence/02-sqlite.json) 和 [路网最短时间核验](evidence/02-route.json)。

## 数据与规划

启动时创建 users、sessions、trips、stops、tasks 五张表。每个用户只访问自己的数据。`GET /api/state` 读取个人行程，`/api/trips` 及其子路径 `/{id}/stops`、`/{id}/tasks` 支持新建、更新、删除。`PUT /api/trips/{id}/order` 接受完整的 ids 列表，事务内核对归属与顺序。`GET /api/showcase` 仅返回示例，`POST /api/plan` 只计算，不直接改库。

每条线路容纳 2 至 10 个地点。普通路线固定第一站和最后一站，往返路线只固定起点。对有方向的站间时间矩阵用 Held–Karp 动态规划求解，时间复杂度 O(n²·2ⁿ)。停留时间逐站累加，回到起点不重复计时。路网结果按模型耗时排序，不含实时交通和停车等待，不能保证实际最早到达。

驾车联网时仅向 [OSRM](https://project-osrm.org/) 发送 WGS84 坐标，用 Table 获取耗时矩阵，用 Route 返回道路折线。第三方服务可能记录请求。演示仅使用单个进程，限制访问频率，进程内短期缓存。步行、骑行、关闭路网或在线服务不可用时按球面直线距离和假定速度估算，虚线不表示可通行道路。请勿以本项目替代实地导航。[服务说明](https://routing.openstreetmap.de/about.html) · [地图纠错](https://www.openstreetmap.org/fixthemap)。

