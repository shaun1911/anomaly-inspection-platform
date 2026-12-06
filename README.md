# AIP · 工业异常检测平台

面向单条产线的表面缺陷检测平台：**中心推理 + 判例沉淀 + 抽检验收**，Windows 单机部署，纯内网运行。

> 当前状态：**v1 可现场试用**。真实训练（anomalib 2.7 + PatchCore）与真实 ONNX 推理已跑通；
> 数据库 schema v17；工位端有 C# 客户端（含 INI 输出、PLC、多区域）。
> 上手看 [`docs/使用说明.md`](docs/使用说明.md)；功能逻辑总览见
> [`docs/diagrams/platform-workflow.html`](docs/diagrams/platform-workflow.html)（可交互流程图）。

---

## 现在能跑什么

| 能力 | 状态 |
|---|---|
| 编码 / 模型 / 版本 / 绑定 / ROI / 阈值 CRUD | ✅ 含停用、归档、解绑、历史 rev |
| **多区域**：一个编码多块 ROI，按「编码+站位」定，不拆编码 | ✅ 含批量粘贴、整代替换、历史留档 |
| 推理链路：解析 → 守门 → 区域裁切 → ONNX → 三态判定 → 证据落库 | ✅ 真实 PatchCore/ONNX |
| 复核队列：按件聚合、领取（15 分钟自动释放）、暂缓回收站、参考样例 | ✅ 键盘可操作 |
| 判例库：去重、冲突检测、软删、来源回指、按件聚合、分页、导出 | ✅ |
| 数据集：零件/模型快照、冻结、校验和、导出、冻结后核对 | ✅ |
| 训练与发布：训练引用冻结数据集 → 候选 → 冒烟 → 导出 ONNX → 发布 → 回滚 | ✅ 真实训练 |
| 设置：39 项 / 9 组运行时配置（抽样、判定、训练、存储、接入、服务、守门、复核、理由） | ✅ 暂存后统一保存 |
| 抽检批次：盲判（不泄底）+ 三方签字 + 漏检/过杀指标 | ✅ |
| 旧协议兼容：现场 NocodeRoi 客户端直连（TCP/WebSocket，模型路径 → 编码/站位/区域） | ✅ 可选开启 |
| 工位端：浏览器面板 `/panel` + C# 客户端（INI 输出、等图、PLC Modbus/S7） | ✅ |
| 五步新建向导 | ✅ |

测试：`pytest` 299 项全绿；`node scripts/web_snapshot.mjs` 14 条路由渲染快照一致。


---

## 快速开始

```powershell
# 1) 依赖（本机已建 .venv；缺失时重建）
python -m venv .venv --system-site-packages
.\.venv\Scripts\python.exe -m pip install -e .\aip

# 2) 起开发服务（自动迁移数据库）
.\.venv\Scripts\python.exe scripts\dev_server.py --port 8100

# 3) 打开界面
#    服务端：http://127.0.0.1:8100/admin
#    工位面板：http://127.0.0.1:8100/panel
#    接口文档：http://127.0.0.1:8100/docs
```

演示数据：

```powershell
.\.venv\Scripts\python.exe scripts\seed_dev.py        # 编码/模型/版本/绑定 + 5 条判定
.\.venv\Scripts\python.exe scripts\seed_cases.py      # ok/ng 判例，供参考样例
```

---

## 文档导航

| 想干什么 | 看这个 |
|---|---|
| 上手用起来（启动、十分钟跑通、每个页面怎么用、排障） | [`docs/使用说明.md`](docs/使用说明.md) |
| 理解功能逻辑（判定链、阈值、复核、训练发布、多区域、旧协议、数据分层） | 同上 §5，配 [`docs/diagrams/platform-workflow.html`](docs/diagrams/platform-workflow.html) |
| 厂商/二次开发对接 | [`docs/api/README.md`](docs/api/README.md)、[`docs/api/endpoints.md`](docs/api/endpoints.md)、`/docs` |
| 现场旧客户端直连 | [`docs/vendor/legacy-protocol.md`](docs/vendor/legacy-protocol.md) |
| C# 工位客户端 | [`station-client/README.md`](station-client/README.md) |
| 部署/迁移/升级 | [`docs/deploy/windows-deploy.md`](docs/deploy/windows-deploy.md) |
| 视觉规范（当前按 Basecamp 语汇） | [`docs/designs/admin-style-basecamp.md`](docs/designs/admin-style-basecamp.md) |
| 管理页组件层与渲染快照 | [`docs/designs/admin-ui-components.md`](docs/designs/admin-ui-components.md) |

## API 文档

- 使用说明：[`docs/api/README.md`](docs/api/README.md)（认证、错误体、判定路由、示例）
- 端点清单：[`docs/api/endpoints.md`](docs/api/endpoints.md)（由 `scripts/gen_api_doc.py` 生成）
- 运行时 Swagger：`/docs`，机器可读：`/openapi.json`


## 部署到另一台电脑（服务端）

服务端**不需要 CUDA/torch**，依赖只有 FastAPI / uvicorn / Pillow / numpy。

```powershell
# 1) 打包（当前机器）
powershell -ExecutionPolicy Bypass -File scripts\package_server.ps1
#    生成 out/aip-server-<时间>.zip（约 7–10 MB）

# 2) 目标机器：解压后
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
powershell -ExecutionPolicy Bypass -File scripts\start.ps1

# 3) 局域网其它电脑访问
#    http://<本机IP>:8100/panel
```

完整步骤（防火墙、开机自启、离线安装、升级回滚、数据搬迁）见
[`docs/deploy/windows-deploy.md`](docs/deploy/windows-deploy.md)。

## 目录结构

```
aip/src/aip/            服务端（store 迁移、cases、importer、settings、api/*）
aip/web/                工位面板与后台页面（单文件，无构建）
aip/src/aip/db/migrations/   SQL 迁移（可升可降，当前 v17）
scripts/                开发服务、演示数据、回填/自检脚本、渲染快照工具
tests/                  pytest（299 项）
docs/使用说明.md         使用说明 + 功能逻辑（给现场/工艺/质量看）
docs/diagrams/          流程图（archify 生成，单文件可交互）
docs/designs/           设计与视觉文档
docs/api/               接口说明与端点清单（生成）
docs/vendor/            厂商对接文档（旧协议、工位端）
station-client/         C# 工位客户端（WinForms）
configs/                白名单等启动级配置
```

---

## 技术栈与约束

- Python 3.12（开发机 3.13 可跑）、FastAPI、SQLite（WAL + 短事务）
- 生产推理用 ONNX，训练侧 torch + anomalib
- **Windows 11 单机部署**，NSSM 托管服务，不用 Docker / WSL
- 纯内网：依赖离线 wheelhouse，不访问公网

---

## 不放进仓库的东西

`.gitignore` 已挡掉：虚拟环境、模型权重、运行时数据（`data/`）、演示视频与音频、打包产物、外部的 anomalib 克隆，以及本地 `.internal/`（决策稿、评审记录、旧版归档）。

需要 anomalib 时自行获取：

```powershell
git clone https://github.com/open-edge-platform/anomalib
```

---

## 阅读顺序

1. [`docs/designs/工业表面缺陷检测平台-v1.md`](docs/designs/工业表面缺陷检测平台-v1.md) — 范围、门槛、验收协议
2. [`docs/designs/page-design.md`](docs/designs/page-design.md) — 页面为何这样分
3. [`docs/tasks/w1-w14.md`](docs/tasks/w1-w14.md) — 任务与人日

---

## 许可

[Apache License 2.0](LICENSE)。可商用、可修改、可再分发，需保留版权与许可声明；附带专利授权。

### 真实训练（2026-11-16）

- 训练后端：anomalib 2.7 + PatchCore（wide_resnet50_2），GPU 独立 worker 进程；
- 训练完自动导出 ONNX（含 `.onnx.data` 权重文件）、在验证集上按过杀预算标定 `th_lo/th_hi`、写入 ROI；
- 任务异步，日志在 `data/runs/<model>-vN/train.log`，结果在 `result.json`；
- Sample1（553 张，334 训练 OK / 83 验证 OK / 68 验证 NG）实测：召回 100%、过杀 1.2%，推理正常。
- Sample2 独立验证：S2 模型在未参与训练的 Validation Data（90 OK / 20 NG）上召回 100%、过杀 2.2%、AUC 0.994。
