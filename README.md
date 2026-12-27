# 行迹 · 旅行路线规划

在地图上标记想去的地方，按照交通耗时规划游览顺序，管理行前清单。基于 FastAPI、Python 3.11、SQLite、Leaflet 和原生 JavaScript 开发。

[访问公网演示](https://hurghh7ryistfdwjv2jgq5jd24.srv.us/) · [私有仓库](https://atomgit.com/gcw_d5SMUfI4/xingji) · [部署方法](#部署与恢复)

![上海一日漫游](evidence/04-home.png)

## 用上海六站试一遍

1. 打开首页，选择驾车，查看未经排序的交通耗时。点击「规划最快路线」，对比下方的节省时间。点击信息卡可以逐段查看。
2. 点击「采用推荐顺序」应用结果，保留撤销机会。点「返回起点」比较往返方案。采用前导出或离开预览，保留的是原顺序。
3. 点击「地图标记」再在图上点选，填写名称、停留分钟与备注。也可以直接搜已加载的地名、示例点，或粘贴 WGS84 纬度和经度，如 `31.226,121.480`。没有全国地址搜索服务，找不到时请放大或移到对应区域。
4. 拖动标记调整坐标，拖动列表调整顺序。手机上可用地点右侧的「…」切换起终点、移动或删除。按 Esc 退出选点或全屏。
5. 访客可临时试用，刷新即还原。登录后把行程保存在自己的账号下。新注册用户附带一条上海示例，可另建行程。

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

## 阶段记录

| 阶段 | 主要工作 | 验收材料 |
| --- | --- | --- |
| 01 项目初始化 | FastAPI、依赖和主页 | [起始页](evidence/01-initial.png) · [健康检查](evidence/01-health.json) |
| 02 SQLite | 行程、地点、待办和路线接口 | [命令行比对](evidence/02-sqlite.json) · [路网实测](evidence/02-route.json) · [分段明细](evidence/02-legs.png) |
| 03 AI Chat | 自然语言指令与确认写入 | [模型记录](evidence/03-ollama.json) · [聊天确认](evidence/03-chat.png) · [清单变化](evidence/03-tasks.png) |
| 04 Ollama 与 RBAC | 登录、授权与地图交互 | [权限实测](evidence/04-roles.json) · [角色管理](evidence/04-admin.png) · [手机页面](evidence/04-mobile.png) |
| 05 导入导出与附件 | 行程备份、文件预览和任务提取 | [文件结果](evidence/05-import.json) · [网页与数据库](evidence/05-ui.json) · [选点](evidence/05-pin.png) · [附件预览](evidence/05-assistant.png) |
| 06 公网部署 | Windows 托管与 HTTPS 验证 | [公网截图](evidence/06-public.png) · [直连请求](evidence/06-live.json) · [网页操作](evidence/06-browser.json) · [回归测试](evidence/06-tests.txt) |

## 数据与规划

启动时创建 users、sessions、trips、stops、tasks 五张表。每个用户只访问自己的数据。`GET /api/state` 读取个人行程，`/api/trips` 及其子路径 `/{id}/stops`、`/{id}/tasks` 支持新建、更新、删除。`PUT /api/trips/{id}/order` 接受完整的 ids 列表，事务内核对归属与顺序。`GET /api/showcase` 仅返回示例，`POST /api/plan` 只计算，不直接改库。

每条线路容纳 2 至 10 个地点。普通路线固定第一站和最后一站，往返路线只固定起点。对有方向的站间时间矩阵用 Held–Karp 动态规划求解，时间复杂度 O(n²·2ⁿ)。停留时间逐站累加，回到起点不重复计时。路网结果按模型耗时排序，不含实时交通和停车等待，不能保证实际最早到达。

驾车联网时仅向 [OSRM](https://project-osrm.org/) 发送 WGS84 坐标，用 Table 获取耗时矩阵，用 Route 返回道路折线。第三方服务可能记录请求。演示仅使用单个进程，限制访问频率，进程内短期缓存。步行、骑行、关闭路网或在线服务不可用时按球面直线距离和假定速度估算，虚线不表示可通行道路。请勿以本项目替代实地导航。[服务说明](https://project-osrm.org/docs/v5.24.0/api/) · [地图纠错](https://www.openstreetmap.org/fixthemap)。

## 旅行助手

- 启动 Ollama 并执行 `ollama pull qwen2.5:1.5b`。默认本机地址为 `http://127.0.0.1:11434`。自动模式优先本机，降级时明确标注规则。云端需在本机 .env 配置兼容 Chat Completions 的 CLOUD_BASE_URL、CLOUD_API_KEY、CLOUD_MODEL，然后重启。密钥不发送给浏览器。本次使用真实本机 Qwen，云端只做模拟测试。
- 登录后在聊天框发送“查看地点”“新增任务 带上相机”“查看我的任务”“把任务 #1 改为 带好证件”“完成任务 #1”或“删除任务 #1”。用列表显示的实际编号替换 #1。
- `POST /api/chat` 接收 trip_id、message、provider 和可选 file。写入前返回预览，须在五分钟内调用 `POST /api/chat/confirm` 并使用一次性确认值。程序重启后预览失效。助手调用和手工修改共用权限、归属及数据校验。

## 角色与账号

使用 `python -m app.seed` 为新数据库生成三套演示数据。只在本机读取数据库同级的 `accounts.txt`，默认位置为 `data/accounts.txt`。随机密码不会上传到 Git。若同名账号已存在，脚本不会覆盖它们。一般演示可在页面自行注册，无需管理员密码。

| 演示账号 | 角色 | 权限 |
| --- | --- | --- |
| visitor | 只读 | 查看自己的行程和清单 |
| reader | 旅行者 | 创建行程、调整地点顺序、修改清单、确认助手操作 |
| admin | 管理员 | 旅行者权限，另可点右上角账号进入「成员与权限」分配角色 |

密码使用 Argon2 处理。会话令牌最长有效 7 天，后端保存摘要，浏览器使用 sessionStorage。修改角色会撤销该用户的旧会话，管理员不能调整自身角色或查看其他用户行程。服务端对所有写入检查角色和归属。

## 地图与素材

页面使用 Leaflet、Lucide、Pbf 和 Mapbox Vector Tile，依赖与[许可证](app/static/vendor/LICENSES.txt)随项目提供。六幅上海地标为独立 SVG。地图数据来自 [OpenFreeMap](https://openfreemap.org/) 和 [OpenMapTiles](https://openmaptiles.org/)，© [OpenStreetMap 贡献者](https://www.openstreetmap.org/copyright)，遵循 [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/)。`app/static/atlas` 保存上海初始视野 21 块原始矢量瓦片，文件名为 z-x-y.pbf，来源快照为 `20261220_080001_pt`。其他区域和缩放级别从 OpenFreeMap 加载，网络失败时可重试。经纬度来自地图，其他地图的加偏坐标需先转换。

第 01 阶段截图从首个提交的原始文件打开。其余界面截图来自集成后复测，关联的是对应功能，未改写早期提交。

## 备份和附件

- 从「导入导出」下载当前行程 JSON，包含地点、停留时间、备注和清单，不包含登录资料或原账号编号。登录后可将访客导出的 JSON 存为新行程。
- 在「导入导出」上传 [JSON](examples/trip.json) 或 [UTF-8 CSV](examples/stops.csv)，文件不超过 1 MB。每次导入会创建新行程，原行程不受影响。文件字段、坐标、任务数量校验失败时整份拒绝。
- 在「旅行助手」选择 [TXT 示例](examples/tasks.txt)，发送「提取待办」，检查预览再点击「确认执行」。限制为 8 KB、2000 字、30 行、每行最多 160 字。TXT 仅交由本机模型或规则处理。聊天附件中的 CSV 和 JSON 也可预览后导入，采用结构化解析。
- 复核接口包括 `GET /api/export?trip_id=1` 和 `POST /api/import`，后者使用 multipart 的 file 字段。只读账号可以导出自己的行程。

### 本地验证

在已安装 requirements-dev.txt 的环境运行 `python -m pytest -q` 和 `ruff check app tests tools`。可选实测脚本会更新同名证据，请先保留原始记录。

| 命令 | 范围与依赖 |
| --- | --- |
| `python tools/check_db.py` | 临时库和 sqlite3 命令行工具，核对权限和事务 |
| `python tools/check_routes.py` | 联网访问 OSRM，对照 24 种途经点顺序 |
| `python tools/check_chat.py` | 本机已运行 Ollama 和对应模型，测试清单及附件 |
| `python tools/check_ui.py` | 占用本机 8167 端口，临时库、sqlite3 CLI、Playwright Chromium，验证选点、编辑删除、应用撤销、附件及导入导出 |

网页实测前执行 `python -m pip install playwright` 和 `python -m playwright install chromium`。浏览器用临时账号运行，默认不读取演示密码。

## 部署与恢复

这次采用 Windows 本机常驻服务加 srv.us 转发。演示站点走 HTTPS，行程数据保存在这台电脑上。中国大陆出口的无代理测试曾成功访问。不同运营商、校园网和日期的访问情况可能不同。转发服务能处理经过它的请求，只用于教学演示，勿上传敏感旅行资料或复用重要密码。

1. 在 Windows 10/11 安装 Python 3.11，首次运行双击「首次安装.cmd」。脚本建虚拟环境、安装依赖、生成本机演示账号并启动。已使用手动命令运行 Uvicorn 时不要再启动第二份服务。
2. 后续使用「启动本地.cmd」或 `python tools/serve.py start`。服务只在 127.0.0.1 的 8166 端口监听。健康检查为 `GET /api/health`。SQLite 默认位于 `data/trip.sqlite3`，建议停服后备份。可用 `TRIP_DB` 指定不同的数据库路径。
3. 公网演示需要 Windows OpenSSH 客户端和允许 SSH 出站的网络。运行「启动公网.cmd」或 `python tools/serve.py start --public`，只转发应用端口。首次在本机用户目录下的 `%LOCALAPPDATA%\FastAPIDemos\xingji` 生成独立身份。只在核验本机和公网健康检查后记录公网地址。
4. 用「查看状态.cmd」或 `python tools/serve.py status` 查看当前地址。`data/public_url.txt` 为实时入口。托管器运行期间会尝试重启异常退出的应用并重连转发。关机、休眠、断网、托管器退出或第三方中断会影响访问，重新启动后请核实地址。此方案无永久域名或可用性承诺。
5. 使用「停止服务.cmd」或 `python tools/serve.py stop` 关闭本项目及公网转发。已开启公网时如要切回仅本机模式，请先停止再启动本地。原有数据库保留。
6. 用 `python tools/verify_live.py` 比对 HTTPS 实际响应、本机文件、权限和任务操作，写入的随机账号会核对归属后清理。若数据库路径改动，先在同一终端设置匹配的 TRIP_DB。用 `python tools/check_public.py` 测试访客规划、采用、撤销及标记刷新，使用 Playwright。

### 可选 Git 更新

在包含 Git 历史的受信任 Windows 部署副本，先用「首次安装.cmd」建好虚拟环境。检查新代码和依赖后，可执行 `git -c core.hooksPath=.githooks pull --ff-only`。当 Git 完成合并，`post-merge` 会在 main 分支对正在运行的项目执行 pytest 和 Ruff，都通过才重启。仅当有已核验的公网地址时恢复公网模式。测试失败不会主动重启，工作目录已更新，需人工检查静态文件和依赖。脚本不保存凭据、不轮询、不自动修改系统启动项。本次只做模拟重启测试，未在本机启用持续拉取。
