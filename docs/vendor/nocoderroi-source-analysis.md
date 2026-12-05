# NocodeRoi 0.1.0 源码分析与适配方案

分析对象：`NocodeRoi-Source-0.1.0.zip`（313 KB，解包后 37 个 Python 文件、约 1.12 万行）
分析日期：2026-12-05
对照对象：本平台（`F:\anomaly`，schema v15）与现有 C# 站位客户端（`F:\anomaly\station-client`）

---

## 0. 一页结论

**它是什么**：一套已经在产线跑过的「目录监控 → 按 ROI 裁剪 → 逐 ROI 请求外部 AI 检测服务 → 写 INI/Excel → 上位机读结果」的 Windows 桌面客户端。Python 3.11 + PySide6，带多配置、去重、断线重连、传统算法通道、自检。它不是模型侧，是**站点侧**。

**和我们的关系**：它是「旧架构」的成熟实现，我们是「新架构」的服务端。两者在 **ROI 归属、模型寻址、判定语义** 三处是根本冲突的，不能直接对接；但在 **产线输出契约（INI/Excel）、文件就绪、去重、传统算法覆盖、多配置** 五处，它比我们现有 C# 客户端完整得多。

**建议路线**（详见 §6）：

1. **P0 兼容适配层（✅ 已完成）**：平台加了一个 `aip/legacy` 服务，按它的协议应答。现场已装的 NocodeRoi **不改客户端**就能用我们的模型；对接说明见 [legacy-protocol.md](legacy-protocol.md)。
2. **P1 平台「编码多区域」（✅ 已完成）**：一个站位多块区域、按产品定义，编码与模型都不拆；`/station/config` 返回 `rois[]`，`/infer` 带 `zone`；旧协议映射可指向区域。
3. **P2 把它剩下的输出与健壮性搬进 C# 客户端**：INI/CSV、去重、文件就绪判定、多配置。C# 端已有 PLC 与复核，不需要重写这部分。
4. **不建议**把 Python 客户端整体 fork 成我们的主站位端：语义冲突（多 ROI vs 单 ROI、客户端自判 vs 服务端判定）比功能缺口更难改，还会引入第二种运行时和第二套打包。

**决策记录**见 §8。

---

## 1. 它到底是什么

| 项 | 值 |
|---|---|
| 产品名 | NOCode ROI 客户端（`APP_TITLE`） |
| 版本 | 0.1.0 |
| 形态 | 单机 Windows 桌面程序（PySide6 窗口 + 后台 asyncio 引擎） |
| 运行时 | Python ≥ 3.11（`.python-version` = 3.11） |
| 依赖 | pyside6 6.12、opencv-python 5.0、numpy 2.x、fastapi 0.162、uvicorn、websockets 17、openpyxl 3.1.5、watchdog 6；打包用 pyinstaller |
| 数据目录 | `%PROGRAMDATA%\NocodeRoi`（失败回落 `%LOCALAPPDATA%`；可用 `NOCODEROI_DATA_ROOT` 覆盖） |
| 配置 | 单文件 `profiles.json`（服务器/接口 + 配置 + 传统算法来源） |
| 状态库 | `state/state.db`（SQLite WAL，4 张表） |
| 控制口 | 内置 HTTP API `0.0.0.0:18080`，UI 启动即起 |

它解决的生产问题很具体：一个相机往固定目录扔图，客户端按零件上配好的若干个 ROI 分别问 AI「这一块 OK 吗」，把每张图每个 ROI 的结果**写进上位机能读的 INI**，同时**留一份 Excel 给工艺**，并把原图的裁剪块按 ROI 分文件夹存下来当证据。

### 它与「检测服务」的分工

```
上位机/产线            NocodeRoi 客户端                    检测侧
─────────            ─────────────────                  ────────────────
丢图 → 目录   →   监控目录 → 等文件写完 → 按 ROI 裁剪
                                         ↓
                              tcp/ws 发 net:<模型路径>#images:<裁剪图>#start
                                         ↓          →  外部 AI 服务（每请求带模型文件路径，
                                         ←  回 Classification: OK;0.41;0.58    自己加载模型）
                              ↓ 用本地阈值再判 OK/NG
                     写 INI（上位机读）/ Excel（工艺看）/ 裁剪图（证据）
```

**关键设计**：模型不是一个服务端注册的版本，而是**每个 ROI 一个文件路径**，由外部服务在收到请求时当场加载。这是它能「无代码配模型」的原因，也是它和我们平台最大的架构分歧点。

---

## 2. 代码地图

按职责分 5 层。括号内为行数。

### 2.1 入口与基础设施

| 文件 | 职责 |
|---|---|
| `run_ui.py` (20) | 加 `src` 到 `sys.path` 后调 `ui.main_window.main()` |
| `cli.py` (58) | `--headless` 跑引擎+HTTP；**提示语「UI not implemented」已过时** |
| `paths.py` (43) | 数据根解析与目录自建、参考图落盘（`profiles/<id>/reference.*`） |
| `branding.py` (24) | 标题/版本/图标（含 PyInstaller `_MEIPASS` 兼容） |
| `autostart.py` (70) | HKCU `Run` 写 `NocodeRoi` 值做开机自启 |
| `connections.py` (19) | 连接状态枚举（Stopped/Unconfigured/Connecting/Connected/…） |

### 2.2 配置与模型

| 文件 | 职责 |
|---|---|
| `models.py` (254) | 全部数据类：`AppConfiguration / DetectionServer / DetectionApi / Profile / RoiDefinition / OutputSettings / TraditionalSource / ImageEvent…` |
| `config.py` (399) | `profiles.json` ↔ 数据类双向映射，含**老字段迁移**（`excelPath`→`excelDir`、旧 INI 模板） |
| `validation.py` (600) | 保存前全量校验（服务器/接口/路径/时限/ROI/输出模板），带错误码与成员名 |
| `framing.py` (69) | TCP 分帧符转义/反解（`\n \r \t \0 \xNN`） |

### 2.3 传输与协议

| 文件 | 职责 |
|---|---|
| `registry.py` (87) | 服务器/接口查找 → `ws:// / wss:// / tcp://` URL 拼装（TCP 用 query 带 framing/encoding/delimiter） |
| `transport.py` (307) | `DetectionClient`：**每配置一条长连接**，`asyncio.Lock` 串行化请求，超时/断线重置，**HTTP 误连检测** |
| `protocol.py` (14) | 请求文本拼装 `net:{model}#images:{crop}#start`，禁 `# ; \r \n` |
| `result_parser.py` (64) | 解析 `Classification: OK;<x>;<ok_conf>`，**用本地阈值重判** |
| `connectivity.py` (256) | 单 ROI 连通性自检：真裁剪 → 真发一次 → 分类错误码（10 种） |

### 2.4 引擎（核心）

| 文件 | 职责 |
|---|---|
| `watcher.py` (255) | watchdog 事件 + **5 秒安全轮询**双保险；输出目录/裁剪目录排除；`ExistingOnly/NewOnly/Both` 三模式 |
| `imaging.py` (212) | 解码重试（6 次，JPEG 未落盘场景）、参考分辨率校验、按 ROI 裁剪 + 唯一文件名、Windows 保留名处理 |
| `pipeline.py` (853) | **一张图的完整事务**：等就绪 → 去重 → 序号 → （可选）等传统结果 → 裁剪 → 逐 ROI 请求 → 解析 → 写 INI → 写 Excel（journal）→ 发事件 |
| `state.py` (243) | SQLite：序号分配、已处理去重、Excel 待写队列、传统结果待补丁 |
| `manager.py` (927) | 配置生命周期（start/stop/连接维持）、事件环形缓冲（200 条）、累计统计、传统结果记录与 Excel 补丁 |
| `outputs.py` (994) | INI 写入（日文件 + 15 KB 滚动 `results.ini` + 保留清理）、Excel 写入（按 ROI 分文件夹、日工作簿、锁文件重试、journal） |
| `traditional.py` (330) | 传统算法 JSON 解析、按工位号/路径匹配配置、ROI 数组与配置 ROI 绑定、结果缓存与等待 |
| `traditional_receiver.py` (397) | 被动 TCP 客户端：6 种分帧（含**无结束符 JSON 帧**解析）、断线退避、原始帧日志 |
| `traditional_pool.py` (166) | 多来源监管：按配置指纹启停/重连，只连被某个配置引用的来源 |

### 2.5 UI 与 API

| 文件 | 职责 |
|---|---|
| `ui/backend.py` (155) | `AsyncBackend(QThread)`：独立事件循环跑引擎，`submit()` 从 UI 线程投协程 |
| `ui/main_window.py` (1399) | 左侧配置列表 + 4 个页签（运行状态/配置/ROI/运行日志）+ 菜单/工具栏/状态栏/托盘式操作 |
| `ui/roi_canvas.py` (428) | QGraphicsView 画 ROI：拖拽新建、8 点缩放、中键平移、滚轮缩放、右键删除、标签与编号绘制 |
| `ui/status_dashboard.py` (661) | 连接状态、累计统计条、进度、图片表（8 列）+ 逐 ROI 明细表（8 列） |
| `ui/profile_form.py` (453) | 三段式表单（基本/输出/结果与运行参数），含传统算法 ROI 覆盖开关 |
| `ui/server_panel.py` (452) | 服务器/接口 CRUD + 连接测试 |
| `ui/traditional_panel.py` (499) | 传统来源 CRUD + **JSON 样例解析器**（现场可贴一条真实报文看匹配结果，很好用） |
| `ui/connectivity_dialog.py` (128) | 连通性结果对话框（传输层/AI 层分开报） |
| `api.py` (179) | 内置 FastAPI 控制口（8 个路由），无鉴权 |

---

## 3. 运行时数据流（一张图的一生）

```
watchdog on_created / 5s poll
   └─ _is_candidate（后缀 + 排除输出目录）→ queue
        └─ ImageFolderWatcher.stream()
             └─ pipeline.process_image(profile, endpoint, path)
                  ① _wait_ready：size>0 且 (size,mtime) 稳定 ≥150ms，最长 file_ready_ms
                     · 文件消失 → 直接跳过（不写幻影错误行）
                     · 超时 → 写 ERROR 结果 + INI + Excel
                  ② state.is_processed(file_key=path|size|mtime_ns) → 是则跳过
                  ③ state.allocate_sequence → 序号
                  ④ use_traditional_roi?
                     ├─ 是 → 事件置 WaitingTraditional，等（默认无限）
                     │       · 收到 → 用其 ROI 坐标替换配置坐标；map 非空时**未覆盖的 ROI 直接禁用**
                     │       · 超时 → 回落配置 ROI，最终状态 WARNING + 中文原因
                     └─ 否 → 跳过
                  ⑤ ImageCropper.crop（全局 Semaphore(4)）
                     · 分辨率不符 → ImageSizeMismatch → 写 ERROR
                     · 每 ROI 存 <cropPath>/<ROI名或ROI_n>/<yyyy-MM-dd>/<模板>-<编号>.<ext>
                  ⑥ 逐 ROI（**串行**）：build_request → DetectionClient.send（每配置一条连接，Lock 串行）
                  ⑦ parse_ai_result(raw, roi.ok_threshold) → OK / NG / 异常
                  ⑧ IniResultWriter.write_result（日 INI 覆盖同 VSN 段 + results.ini 追加滚 15KB）
                  ⑨ Excel append（先写 SQLite journal → flush → 成功才 mark_written）
                  ⑩ 事件回填 → UI 表 + 累计统计
```

**状态机**（`ImageStatus`）：`WaitingTraditional → Processing → Success | Partial | Warning | Error`

- `Partial`：ROI 部分成功（有的裁剪/请求失败）
- `Warning`：AI 全成功，但传统结果缺失/超时/未匹配/Excel 写失败

**吞吐特性**：全部串行——一张图 N 个 ROI 依次 `await`，同一配置同时只有一个请求在飞。稳定但上限 = `1 / Σ每ROI延迟`。对 5 秒节拍的产线够用，对高速线不够。

---

## 4. 五个关键机制（要看懂它的价值就在这）

### 4.1 请求/应答协议（它的「对外契约」）

请求（原文，一行）：

```
net:{模型文件路径}#images:{裁剪图路径}#start
```

应答（首行，大小写不敏感）：

```
Classification: OK;0.41437;0.58563
                 ↑状态  ↑忽略   ↑OK 置信度
```

`result_parser` 的规则很值得注意：

- **不采信 AI 的首字段判定**，只用第三段「OK 置信度」与本地每个 ROI 的 `ok_threshold` 比较：`conf >= threshold → OK`，否则 `NG`。
- 首字段必须是 `OK`/`NG`，否则记「异常」。
- 段数 <3、置信度非数、置信度不在 0–1 → 一律「异常」，不猜。
- **判定权在客户端**，模型侧只报分数。这与我们平台「服务端出三态」相反。

### 4.2 传输层（比一般客户端扎实）

- 3 种 scheme：`ws` / `wss` / `tcp`（TCP 参数放 URL query：`?framing=Newline&encoding=utf-8`）
- 检测请求侧 5 种可用分帧：Newline / Crlf / Nul / Length32（大端 4 字节）/ Custom（转义分隔符）；JSON 分帧只在**接收**侧实现
- 单条消息上限 8 MB
- **连错端口诊断**：TCP 收到 `HTTP/1.x ...` 时抛 `HttpErrorResponse` 并明确提示「该端口是 HTTP 服务，请改选 WebSocket」——现场最常踩的坑
- 断线由 `manager._maintain_detection_connection` 维持：1s→30s 指数退避重连，UI 有手动「连接」按钮
- 收到半包（服务端发完就关连接）时接受 partial，不直接失败

### 4.3 传统算法通道（它真正的「差异化」）

第二条**被动 TCP 连接**，接收产线另一套传统视觉程序的结果，JSON 形如：

```json
{
  "station": "ST-01",
  "imagePath": "C:\\...\\a.bmp",
  "result": "OK",
  "rois": [
    {"x": 10, "y": 20, "width": 100, "height": 50},
    {"x": 140, "y": 20, "width": 100, "height": 50}
  ]
}
```

用途有三层：

1. **结果列**：把传统算法的 OK/NG 写进 Excel 的「传统算法」列（整图 + 逐 ROI），便于工艺比对 AI 与传统谁更准。
2. **ROI 动态覆盖**：`useTraditionalRoi=true` 时，用它给的坐标**替换**配置里的 ROI 再裁剪；`rois` 非空时未覆盖的 ROI 直接禁用（这套坐标即本张图的权威）。
3. **先到后到都处理**：早到 → 缓存，等 AI 行写完再补丁 Excel；晚到 → journal 排队，下次处理该图时重试；同时回填已渲染的 UI 行。

匹配顺序：**工位号优先，图片路径兜底**（配置的 `source_path` 最长前缀匹配）。字段名可配（`station/imagePath/result/rois` 四个键都可在 UI 改），JSON 分帧支持**无结束符的对象流**（用 `raw_decode` 增量吃）。

> 这就是它和我们在 §5.3 的根本分歧：**ROI 坐标归谁管**。

### 4.4 结果落地（产线契约，我们目前没有）

**INI**（上位机读）：

```ini
[AI Nocode Test Result VPPASF-10849-CP12345678]
VSN=VPPASF-10849-CP12345678
Result=OK
ROI_1=OK
ROI_1_Response=Classification: OK;0.41437;0.58563
ROI_2=NG
ROI_2_Response=Classification: OK;0.41437;0.41234
```

- 默认文件名 `{yyyy-MM-dd}.ini`，**一天一个文件**，同 VSN 重跑**替换该段**而不是追加重复段
- 同时维护 `results.ini`（所有结果，**达 15 KB 从头截断**）供只要「最近一条」的读取方
- 编码可选 UTF-8 无 BOM / UTF-8 BOM / UTF-16LE BOM / GBK；**文件 BOM 与设置不符时报错而非乱写**
- 保留策略按文件名里的 `YYYY-MM-DD` 删旧日文件，不碰 `results.ini` 与非 INI

**Excel**（工艺看）：`<excelDir>/<ROI名>/<yyyy-MM-dd>.xlsx`，13 列：
`序号 时间 配置 图形编号 原图 ROI 发送内容 接受内容 耗时(ms) AI结果 阈值 传统算法 备注`

- 写盘前先落 SQLite journal（`ExcelRow`），写成功才 `mark_written`；失败留在库里下次 flush，**不阻塞产线**
- 检测 `~$xxx.xlsx` 锁文件 + 退避重试，提示「请关闭 Excel/WPS」

### 4.5 去重与序号

`file_key = 绝对路径 | 文件大小 | mtime_ns`，命中 `ProcessedFile` 就跳过；序号按配置单调递增（`ProfileState.LastSequence`）。同一路径被清理工具删掉后重新拷回，`on_deleted` 会把它从内存 seen 集合摘掉，允许重新处理。

**局限**（对我们有参考价值）：key 含 mtime，所以**文件内容相同但被重写会重复处理**；反之**换模型后同一张图重放会被去重跳过**——这正是我们平台已记录的同类限制。

---

## 5. 与本平台的对照（核心章节）

### 5.1 一句话对照

| | NocodeRoi 0.1.0 | 本平台（v15） |
|---|---|---|
| 定位 | 站点客户端（含输出契约） | 服务端（训练/推理/复核/管理） |
| 模型寻址 | 每 ROI 一个**文件路径**，检测服务当场加载 | 每个**编码**绑定模型；版本由平台解析 |
| 判定 | 客户端用 OK 置信度 + 阈值自判（二态） | 服务端出 `ok/ng/gray`（双阈值）+ `pass/block/review` 动作 |
| ROI | 每配置 N 个 ROI；可被传统算法动态覆盖 | 每（编码，站位）**1 个** `roi_rect`；中心管理，三级优先 |
| 传输 | ws/wss/裸 TCP，单问单答 | HTTP multipart，`sync=1` 一次往返 |
| 认证 | 无 | `X-Station-Token` |
| 幂等 | 本地 `file_key` 去重 | `Idempotency-Key` 或 `sha256(payload)` → `duplicate` |
| 结果 | INI + Excel 文件 | SQLite 结果库 + 复核/反馈/案例闭环 |
| 多配置 | 原生支持（列表 + 独立启停 + 自动启动） | 一个客户端进程一个站位 |

### 5.2 三处**不能直接对齐**的地方（必须先决策）

**① 多 ROI vs 单 ROI（最硬）**

它有 `Profile.rois[]`，每个 ROI 有自己的模型、阈值、名称，一张图发 N 次请求，INI 里写 `ROI_1..ROI_n`。
我们只有 `roi_profile(code, station) → 一个 [x1,y1,x2,y2]`，一个版本一个裁片、一次推理、一个分数。

三条出路：

- **(a) 一 ROI 一编码**：现场把「零件+区域」拆成多个编码（如 `CP` / `CP-Z2`），客户端一个 ROI 对一条编码。**不改平台**，但现场编码数膨胀、INI 的 `ROI_n` 语义要自己拼。
- **(b) 客户端聚合**：客户端按 N 个 ROI 各发一次 `/infer`，本地合成 INI 的 `Result/ROI_n`。**不改平台**，但一次检 N 次推理、N 倍延迟，且判定权仍在服务端（三态合成要客户端自己定规则）。
- **(c) 平台支持多 ROI 版本**：`config_rev` 从单 rect 扩成数组、训练按区域出多模型、结果表多结果行。**改动最大**（训练/数据/推理/结果/复核全链路）。

> **已定（2026-12-05）**：现场是「每工位多个 ROI，且不同产品 ROI 不同，必须按产品定义」，因此走 **(c) 的轻量版**——新增「区域（zone）」概念，ROI 集合挂在编码上（`(code, station) → [{key,name,rect}]`），**不拆编码**。模型仍按编码绑定，区域只决定裁剪与逐区域判定；`config_rev.roi_rect` 保留作单区域产品的旧路径。落地顺序见 §7 P1；P0 兼容层用 `zone_key` 映射先挂上，不依赖 v16。
>
> 否决 (a)：编码是 MES/标签的身份，掺 `-Z1` 会污染白名单、案例统计与换型；
> 否决 (b)：一次检 N 次推理，节拍不可接受。

**② 单问单答 vs 三态 + 人工复核**

我们返回 `decision.action = pass | block | review`，gray 要人看；它只有 OK/NG。

> **已定**：`gray → NG + 自动进复核队列`。结果行仍以 `label='gray'` 落库（复核页照常能看到），只在对客户端的应答里塌缩成 NG。宁可拦下让人看一眼，也不放行。

**③ 客户端自判 vs 服务端判定**

它的 `ok_threshold` 在客户端、按 ROI 配；我们的 `th_lo/th_hi` 在服务端、按版本+roi_rev 存在数据库、改动有审计。若保留客户端阈值，同一模型在不同机台可能判出不同结果——**违背我们「判定可复现」的底线**。

> **已定**：兼容层把我们的判定**二值编码**进 `ok_conf`——判定 OK 输出 `1.0`，否则 `0.0`，这样客户端任何 `[0,1]` 阈值都会还原我们的结论；真实异常分数放进客户端**忽略的第二段**，供 Excel 追溯：
> `Classification: OK;0.137;1.0`（第 2 段 = 原始 anomaly score，第 3 段 = 判定）
> 现场 NocodeRoi 的 `ok_threshold` 从此不参与判定（保留 0.8 只为显示）。

### 5.3 ROI 归属权：两种答案

| | NocodeRoi | 我们 |
|---|---|---|
| 谁定坐标 | 现场配置，或传统算法**每张图**给 | 中心按「编码+具体站位 → 编码默认 → 版本」解析 |
| 换相机的代价 | 现场改坐标即可 | 管理页改一条 profile，所有站点下次拉配置生效 |
| 一致性 | 各站点可能不一致 | 全局一致、有 rev 与操作人 |
| 换型 | 配置文件级 | 编码级，切编码即切 ROI |

结论：**中心管理是对的**，它的「传统算法动态坐标」在有一种真实场景下不可替代——**零件位置随夹具漂移**，固定 ROI 会切偏。折中建议：平台 `roi_profile` 增加可选 `source='external'` 的覆盖入口（客户端上报实测框，平台记 rev + 审计），而不是让客户端静默替换。

### 5.4 概念映射表（做适配时照这个改）

| NocodeRoi | 本平台对应 | 处理方式 |
|---|---|---|
| `Profile` | 站位客户端的一条「工位配置」 | 保留；**新增** `code`（编码）与 `station`（站位名） |
| `Profile.name` | 无 | 保留为本地显示名 |
| `RoiDefinition.model_path` | 无（平台按编码解析版本） | 平台模式下**删除**；兼容模式下用作映射键 |
| `RoiDefinition.ok_threshold` | `threshold_rev.th_lo/th_hi` | 平台模式下只读展示，不参与判定 |
| `RoiDefinition.x/y/w/h` | `roi_profile.roi_rect` | 平台模式从 `/station/config` 拉，本地只读预览 |
| `DetectionServer` + `DetectionApi` | `base_url` + `station_token` | 大幅简化：一个地址一个令牌 |
| `Profile.timeouts.connect_ms/response_ms` | 同义 | 保留 |
| `Profile.timeouts.file_ready_ms` | 客户端自定 | 保留（很实用） |
| `Profile.source_path/extensions/process_mode` | 客户端自定 | 原样保留 |
| `OutputSettings`（INI/Excel/裁剪图） | 无 | **原样保留**，这是产线契约 |
| `TraditionalSource` | 无 | 可选保留；坐标覆盖需平台侧支持 |
| `Profile.station_number` | `station`（`/station/config?station=`） | 合并为同一字段 |
| `StateStore.ProcessedFile` | 平台 `Idempotency-Key` | 两者都留：本地防重放，平台防重传 |
| `ImageEvent`/`ImageTotals` | 平台结果表 + 客户端本地统计 | 保留本地统计（离线也能看） |

### 5.5 接口层面对接细节（会踩的坑）

1. **`/infer` 收的是「已裁好的片」**，且服务端会按自己的 `roi_rect` 校验尺寸；`infer.crop_size_tolerance` 非 0 时，客户端用别的坐标裁会被 `crop_roi_mismatch` 422 拒掉。→ 平台模式下**必须以 `/station/config` 的 roi 为准**，或把该设置置 0。
2. **`/infer` 有裁片质量门禁**（`check_gate`：最小边长 / 过暗 / 过曝 / 对比度，返回 `crop_too_small`、`crop_unreadable`、`crop_too_dark`、`crop_too_bright`、`crop_low_contrast`），均 422 + 中文 `action`（如「检查光源亮度」）。客户端要把它当「重新取图」而不是「NG」，否则会把光源问题记成品质量事故。
3. **`sync=1` 返回 200，否则 202 + 轮询 `/infer/{job_id}`**。它的客户端是同步语义，用 `sync=1` 天然匹配。
4. **`/station/config` 有 7 种错误码**（`unknown_code / code_archived / code_inactive / no_binding / no_active_version / no_config / not_in_shift`），每种都带 `action` 文案——客户端应原样展示，不要自己编提示。
5. **白名单（班次）**：`not_in_shift` 在换型时会打到现场，客户端要能一键跳到管理页换编码。

---

## 6. 三条适配路线与推荐

### 路线 A：平台侧「兼容适配层」（让旧客户端直接连我们）

在平台加一个 `/legacy` TCP+WS 服务，按它的协议收发：

```
收: net:{model_path}#images:{crop_path}#start
回: Classification: OK;0.0;<ok_conf>
```

- 维护 `model_path → (code, station, zone_key)` 映射表（管理页可维护）
- 收到请求 → 校验图片路径在白名单目录内 → 读裁剪图 → 走与 `/infer` 相同的提交/判定链路 → **把判定二值编码**：`OK → Classification: OK;<原始score>;1.0`，否则 `;0.0`（见 §5.2 ③）
- `gray` 塌缩为 NG（结果行仍是 gray，进复核队列，见 §5.2 ②）

**成本**：1–2 天（传输层 ≈200 行 + 映射表 + 管理页一栏 + 8–10 个测试）
**收益**：现场已装的 NocodeRoi **一行不改**就用上我们的模型；我们能立刻替换掉他们原来的检测服务
**代价**：单问单答、无令牌（靠监听地址+目录白名单收敛）、`gray` 被降级为 NG
**前提**：现场确有 NocodeRoi 在跑（**已确认：有**）

### 路线 B：fork 它的 Python 客户端当主站位端

保留 UI/输出/去重/传统通道，改 4 处：`transport.py`（改成 HTTP `/infer`）、`pipeline.py`（不再按 model_path 发，改按 code+station）、`models.py/config.py`（字段替换）、`result_parser` 换成「读服务端 decision」。

**成本**：3–5 天（含 PLC 缺失要补 pymodbus/python-snap7）
**收益**：立刻拥有全部现场习惯 + 完整界面
**代价**：PySide6 + OpenCV 打包约 120–200 MB；第二种运行时；判定/ROI 语义仍需掰；PLC 生态弱（Sharp7 是纯托管，snap7 要带原生 DLL）
**结论**：除非产线明确要求「就用这个界面」，否则不推荐。

### 路线 C：把它的能力搬进现有 C# 客户端

只搬我们缺的事：① INI 输出 ② CSV 输出（**已定：CSV 即可，不做 xlsx**）③ 文件就绪判定 ④ 本地去重 ⑤ 多配置 ⑥ 传统算法通道（可选）。

**成本**：2–3 天（不含 ⑤⑥）
**收益**：体积 <1 MB + Sharp7；已有 PLC/复核/心跳；单一运行时
**代价**：没有 SQLite（.NET Framework 4.8 无内置）→ 去重/journal 用 **JSONL 追加文件** 代替即可（够用，且无依赖）
**结论**：**推荐作为主线**（P2 起）。

### 推荐组合

```
P0  路线 A：兼容适配层                    ✅ 已完成：旧客户端零改动接到我们的模型
P1  平台 v17：编码多区域（zone）           ✅ 已完成：多 ROI 按产品定义，编码不拆、模型不拆
P2  路线 C 的 ①②③④（INI/CSV/就绪/去重）   → C# 客户端满足产线输出契约
P3  路线 C 的 ⑤⑥（多配置/传统通道）        → 只在客户真的要多工位/坐标漂移时做
×   路线 B 不做，除非用户指定
```

理由一句话：**语义冲突改不动，功能缺口补得上**。P0 用映射绕开语义冲突先把现场接过来，P1 再把「多 ROI」这个名字下的东西按我们的方式建对。

---

## 7. 分阶段实施计划

### P0：兼容适配层（**已完成 2026-12-05**）

| 步骤 | 产出 | 状态 |
|---|---|---|
| P0-1 | 迁移 `0016_legacy_adaptor.sql`：`legacy_model_map(model_path, key, code, station, active)` + 8 个 `legacy.*` 设置 | ✅ 可正反跑 |
| P0-2 | `aip/legacy/protocol.py`：请求解析 + `Classification` 应答（判定二值编码） | ✅ |
| P0-3 | `aip/legacy/server.py`：TCP（Newline/Crlf/Nul/Length32/Custom）+ WebSocket，随应用 lifespan 启停 | ✅ 真连通过 |
| P0-4 | `aip/legacy/service.py`：路径白名单 → 读图 → 复用 `/infer` 的解析/门禁/作业/判定链路 | ✅ 同一 job/结果表 |
| P0-5 | 管理页「设置 → 接入」：映射维护 + 最近请求 + 监听状态 | ✅ |
| P0-6 | `docs/vendor/legacy-protocol.md` + `scripts/smoke_legacy_adaptor.py` | ✅ 自检 PASS |

落地时比计划多做一件：把「编码 → 版本/阈值」与「取模型 → 预测」抽到 `aip/serving/run.py`，
让 `/infer` 与兼容接口共用同一份 SQL 与同一个执行顺序（**先拿到模型再建作业**，否则模型加载
失败会留下永远 `queued` 的死作业，而按图片哈希去重的入口会把后续同图请求都指到它上面）。
平台测试 245 → 279。

安全约束：**只允许读白名单目录**（`legacy.allowed_roots`，默认空 = 全部拒绝）下的文件；路径 realpath 归一后再判断，禁止 `..` 逃逸；单请求图片上限 32 MB。

### P1：平台 v17「编码多区域」（**已完成 2026-12-05**）

| 步骤 | 产出 | 状态 |
|---|---|---|
| P1-1 | 迁移 `0017_roi_zone.sql`：`roi_zone(product_code_id, station_id, rev, zone_key, name, rect, sort)` + 回填（存量 `roi_profile` → `key='default'`） | ✅ 回填有测试 |
| P1-2 | `/station/config` 增加 `rois:[{key,name,rect}]`，`roi_rect` 仍返回第一个 | ✅ 老客户端不受影响 |
| P1-3 | `/infer` 增加可选 `zone`；`inference_result.zone_key`；幂等键带区域 | ✅ 不传 zone 与今日一致 |
| P1-4 | 管理页编码详情：区域行编辑器 + 批量粘贴 + 整代/撤销 | ✅ |
| P1-5 | ~~训练按区域裁剪~~ | ⛔ 不需要：训练读的是判例裁片（已裁好），`config_rev.roi_rect` 只是记录，不参与裁剪 |
| P1-6 | 旧协议映射增加 `zone_key`（同一编码的不同区域） | ✅ 编码不再按区域拆分 |

实施中修正了计划里的两处判断，记录如下：

1. **不做「每区域独立阈值」**。阈值挂在「版本 + roi_rev」上已经够用，再加一个区域维度会让
   阈值也变成一张二维表，复核与过杀统计都要跟着改。区域只决定裁哪块、结果怎么分组。
   某块区域确实需要不同灵敏度时，正确做法是给它单独绑模型（另立编码/版本），而不是偷偷改阈值。
2. **区域是「整代替换」而不是逐条改**：一次保存 = 新 rev，旧代整份留档。这样审计里能还原
   当时那块区域长什么样，而不用在 `audit_log` 里拼碎片。

同时把「每个 ROI 一个模型路径」这个旧客户端特征接上了：`legacy_model_map.zone_key` 让
多条映射指向**同一编码的不同区域**，白名单/案例/统计不必因为区域而膨胀成多个编码。

自有 C# 工位客户端也已支持（`0c8e405`）：换型时读 `rois[]`，逐块裁剪逐块推图（带 `zone`），
任一区域 NG → 整件 NG，复核/误判指到「导致结论的那块区域」的结果上；`rois` 为空时行为与升级前一致。

### P2：C# 客户端补输出契约（**第一批已完成 2026-12-06**）

| 步骤 | 产出 | 状态 |
|---|---|---|
| P2-1 | `Outputs.cs`：INI 写入（日文件 + 同 VSN 覆盖 + 4 种编码）+ `results.ini` 15 KB 滚动 + 按日清理 | ✅ 逐字节测试 |
| P2-2 | `Csv.cs`：按区域分文件夹的日 CSV（13 列、UTF-8 BOM） | ⏳ 下一批 |
| P2-3 | `FileReady.cs`：非空 + 大小/mtime 稳定 150ms；消失跳过；超时写 FileNotReady | ✅ |
| P2-4 | `ProcessedStore.cs`：JSONL 记录 `path\|size\|mtime` 本地去重 | ⏳ 下一批 |
| P2-5 | 现状保留：PLC / 复核 / 心跳 / misjudge 不动 | ✅ 平台 296 项测试通过 |

两条实施记录：

- 没有 NUnit/xUnit 可用（.NET Framework 4.8 单文件 csc 编译），所以加了 `StationClient.Tests.cs`
  \+ `build-tests.ps1`：只编译 `Outputs.cs`/`FileReady.cs` 跑 48 项断言，可在构建机上跑，
  含「日文件逐字节与旧客户端格式一致」这条硬断言。写入逻辑以后再动，先跑这个。
- 行尾用 CRLF（旧客户端是 LF），段结构与内容一致；Windows 的 INI 读取器对 CRLF 更友好。
  这是**有意的偏差**，记录在此以免以后被当成 bug 修掉。

### P3：多配置与传统通道（仅在客户确认需要时）

- 多配置：`StationConfig` 从单例变列表 + 左侧列表 UI + 独立启停
- 传统通道：`TraditionalClient.cs`（TCP 客户端、6 种分帧、JSON 增量解析、工位号→配置匹配）；坐标覆盖**走平台**而不是本地替换（见 §5.3）

---

## 8. 决策记录（2026-12-05 已定）

| # | 问题 | 决定 |
|---|---|---|
| 1 | 现场是否在跑 NocodeRoi | **有** → P0 立即做；旧客户端零改动接到我们的模型 |
| 2 | 一个工位几个 ROI | **多个且固定，但随产品变化、必须按产品定义** → 走 §5.2 ① 的 (c) 轻量版：平台 v16 支持「编码多区域」，**不拆编码、不拆模型** |
| 3 | Excel 怎么出 | **CSV 即可**（不做 xlsx、不引 OpenXML）→ C# 侧 `Csv.cs`，UTF-8 BOM |
| 4 | gray 怎么塌缩 | **gray → NG + 进复核队列**（结果行仍记 gray，复核页可见） |

连带确定的两条实现细节：

- **判定不走客户端**：兼容层把结论编码进 `ok_conf`（OK→`1.0`，否则→`0.0`），真实分数放被忽略的第 2 段。
- **ROI 归属**：中心（编码+站位）为权威；「传统算法动态坐标」只在零件夹持漂移确有其事时才补 `source='external'` 入口，且必须留 rev 与审计（不在 P0/P1 范围）。

---

## 9. 附录 A：原文格式速查

**请求**
```
net:D:\models\cp-v3.onnx#images:\\share\crop\a-1.bmp#start
```

**应答**
```
Classification: OK;0.41437;0.58563
```

**INI（日文件，同名 VSN 覆盖）**
```ini
[AI Nocode Test Result <图片名去扩展名>]
VSN=<图片名去扩展名>
Result=OK|NG
ROI_<n>=OK|NG
ROI_<n>_Response=<原始应答，换行转义为 \n>
```

**Excel 13 列**
`序号 时间 配置 图形编号(图片名-ROI号) 原图 ROI 发送内容 接受内容 耗时(ms) AI结果 阈值 传统算法 备注`

**SQLite 4 表**
`ProfileState(ProfileId,LastSequence)` / `ProcessedFile(ProfileId,FileKey,Sequence)` / `ExcelRow(ProfileId,PayloadJson,Written)` / `TraditionalUpdate(ProfileId,ImageName,Result,ByRoiJson)`

**HTTP 控制口（8 路由，无鉴权）**
`GET /api/health`、`GET /api/profiles`、`GET /api/profiles/{id}`、`GET /api/profiles/{id}/status`、`PUT /api/profiles/{id}/source-path`、`POST /api/profiles/{id}/start`、`POST /api/profiles/{id}/stop`、`PUT /api/profiles/{id}/enabled`

---

## 10. 附录 B：源码里的「配了但没接线」清单（工程债）

做适配时**不要**以为这些功能存在：

| 字段/功能 | 现状 |
|---|---|
| `output.archive_path` / `archive_retention_days` | 只用于把目录排除出扫描，**从不归档原图** |
| `output.crop_retention_days` | 只序列化，**没有清理实现**（只有 INI 有保留清理） |
| `profile.queue_capacity` | 只校验 >0，**队列实际无上限**（`asyncio.Queue()` 无 maxsize） |
| `retry.send_retry` | **从未使用**（请求失败即记错，不重发） |
| `httpApi.allowed_cidrs` / `api_key_enabled` | 序列化但**API 完全不校验** → 控制口 0.0.0.0:18080 实际裸奔 |
| `DetectionApi.code` | 只做唯一性校验，运行时不参与寻址 |
| `output.ini_file_name_template` | 旧字段，已被 `monthlyIniFileNameTemplate` 取代 |
| `cli.py` 提示「UI not implemented」 | 与实际不符（UI 是主入口） |
| 测试 | `pyproject` 指向 `tests/`，**zip 内没有测试目录** |
| 吞吐 | 每配置串行 + 每图串行 ROI，无并发 |

另有两处值得**照抄**的细节：

1. **`_wait_ready` 的三态返回**（就绪/超时/已消失），把「文件被清理工具删了」和「写得慢」分开处理——避免 60 秒空等和幻影错误行。
2. **`imaging` 的解码重试**（6 次退避，读二进制头 hex 报错）——现场「文件在但打不开」几乎都是 JPEG 尾标记没落盘。

---

## 11. 附录 C：本次分析未覆盖的范围

- 未运行该程序（无 Python 3.11 + PySide6 环境）；结论来自源码静态阅读
- 未拿到它的「检测服务器」实现，`Classification` 协议的另一端行为未知（如是否并发、是否复用模型缓存）
- 未做安全审计（仅标注 HTTP 控制口无鉴权）
- `NocodeRoi-Source-0.1.0.zip` 与解包目录保留在 `F:\anomaly\_vendor\nocoderRoi\`，仅作对照参考，**未纳入 git**（`.gitignore` 建议加 `_vendor/`）
