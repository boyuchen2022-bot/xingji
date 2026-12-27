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

