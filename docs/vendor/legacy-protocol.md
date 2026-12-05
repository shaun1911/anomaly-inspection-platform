# 旧协议兼容接口（NocodeRoi 0.1.0）对接说明

给**现场已装 NocodeRoi 客户端的产线**用：客户端一行不改，只把「检测服务器」地址指到本平台，
就能用平台的模型出判定。INI/Excel/裁剪图仍由客户端自己写，上位机与工艺的读法完全不变。

> 适用对象：产线电气/视觉工程师、厂商实施。读完能独立接线并自检。
> 平台侧实现：`aip/legacy/`（协议 `protocol.py`、映射 `mapping.py`、服务 `service.py`、监听 `server.py`）。

---

## 1. 拓扑

```
旧客户端（NocodeRoi）                本平台                      共享目录
─────────────────────         ────────────────────       ──────────────────
监控图目录 → 按 ROI 裁剪  →   旧协议监听 TCP/WS      ←──   裁剪图（客户端写、平台读）
                  │                  │
                  │  net:<模型路径>#images:<裁剪图>#start
                  │─────────────────▶│  模型路径 → 编码（映射表）
                  │                  │  → 版本/阈值/门禁/判定（与 /infer 同一链路）
                  │◀─────────────────│  Classification: OK;<原始分数>;1.0
                  ↓
        写 INI（上位机读）/ Excel（工艺看）
```

两个前提，实施时必须确认：

1. **裁剪图目录双方都能访问**（同机，或客户端写共享目录、平台能读到同一路径）。旧协议传的是**路径**不是图片字节。
2. 平台进程对那个目录**有读权限**，且在平台的「允许读取目录」白名单里（默认空 = 全部拒绝）。

---

## 2. 平台侧配三步

### 2.1 允许读取的目录（安全边界，必须先配）

管理页 → **设置 → 接入 → 旧协议允许读取的目录**（`legacy.allowed_roots`），填客户端写裁剪图的目录，例如：

```
D:\Nocode\crop
\\FILESRV\vision\crop
```

- 空 = **全部拒绝**（报文里的路径一律回 `image_not_allowed`）。
- 平台会把路径 realpath 归一后再比较，`..` 逃逸不通过。
- 单图上限：`legacy.max_image_mb`（默认 32 MB）。

### 2.2 开关与端口

同一页：

| 设置项 | 默认 | 说明 |
|---|---|---|
| `legacy.enabled` | 关 | 开启后监听；**改完要重启服务** |
| `legacy.bind` | `0.0.0.0` | 只给产线网段时填本机产线网卡 IP |
| `legacy.tcp_port` | `9000` | 旧客户端 DetectionServer 默认端口；0 = 不监听 TCP |
| `legacy.ws_port` | `9001` | 客户端选 WebSocket 时用；0 = 不监听 |
| `legacy.tcp_framing` | `Newline` | Newline / Crlf / Nul / Length32 / Custom，**必须与客户端一致** |
| `legacy.tcp_delimiter` | `\n` | 仅 Custom 生效，支持 `\r` `\n` `\0` `\xNN` |

### 2.3 模型路径 → 编码映射

管理页 → **设置 → 接入 → 旧协议兼容（NocodeRoi 0.1.0）**，逐个填：

| 字段 | 例 | 说明 |
|---|---|---|
| 模型路径 | `D:\models\vptxdf-cp-v4.onnx` | 旧客户端 ROI 里填的「模型路径」，**原样照抄** |
| 编码 | `VPTXDF-18B955-CP` | 平台里的产品编码（必须已存在） |
| 站位 | `S1` | 可空；空则记作 `legacy` |
| 区域 | `z2` | 可空。多 ROI 产品用：多条映射指向同一编码的不同区域 |
| 启用 | 开 | 停用后该路径回 `mapping_disabled` |

匹配是**大小写与斜杠方向不敏感**的（`d:/models/x.onnx` 与 `D:\models\x.onnx` 同一条）。
同一模型路径只能映射到一个编码；换型号就改映射，不用动客户端。

### 多 ROI 产品怎么配（重点）

旧客户端是「每个 ROI 一个模型路径」，平台是「一个编码一个模型、多块区域」。两者靠**区域（zone）**对齐：

```
旧客户端 ROI 1  D:\models\cp-zone1.onnx  ──映射──▶  编码 CP / 站位 S1 / 区域 z1
旧客户端 ROI 2  D:\models\cp-zone2.onnx  ──映射──▶  编码 CP / 站位 S1 / 区域 z2
```

- 编码仍是 **CP**（不用拆成 `CP-Z1`、`CP-Z2`），白名单、案例、统计都不受影响；
- 判定结果按区域分开记录，管理页能看出是哪一块区域出的事；
- 区域在**管理页 → 编码详情 → 配置 → 按站位区域** 里画（或从视觉软件批量粘贴坐标）；
- 映射里填了区域但平台上没有这块区域 → 请求直接回 `ERROR: unknown_zone`，当场暴露配置错。

> 若同一个产品的所有区域都用**同一个模型文件**，那只需要一条映射、不填区域即可——
> 平台会把它当单区域产品处理，行为与升级前一致。


---

## 3. 客户端侧只改一处

NocodeRoi → **服务器/接口设置** → 把 DetectionServer 指向平台：

| 客户端字段 | 填 |
|---|---|
| 通讯方式 | TCP（或 WebSocket） |
| 主机 | 平台 IP |
| 端口 | 9000（TCP）或 9001（WS） |
| TCP 分帧 | Newline（与平台 `legacy.tcp_framing` 一致） |
| TCP 编码 | utf-8 |

**`OK 阈值` 从此不参与判定**，保留 0.8 只为界面显示。原因见下节。

---

## 4. 报文与应答

### 请求（客户端原样发出）

```
net:<模型路径>#images:<裁剪图路径>#start
```

### 应答

```
Classification: OK;0.13700;1.0
                 │      │     └── 判定：1.0 = OK，0.0 = NG
                 │      └──────── 原始异常分数（客户端忽略，写进 Excel「接受内容」列可追溯）
                 └─────────────── 状态字：OK / NG
```

**为什么第三段只有 0/1**：旧客户端会拿自己每个 ROI 的 `ok_threshold` 与第三段比较
（`>= 阈值 → OK`）。如果回真实置信度，**判定权就跑到现场配置里**，同一模型在不同机台可能
判出不同结论。回 1.0/0.0 后，任何 `[0,1]` 阈值都会还原平台结论。

---

## 5. 错误应答（客户端会显示为「异常」，INI 里汇总为 NG）

```
ERROR: <code>|<一句中文>
```

| code | 含义 | 现场动作 |
|---|---|---|
| `unmapped_model` | 模型路径没配映射 | 在管理页加一条映射；可用「试解析」确认路径 |
| `mapping_disabled` | 映射被停用 | 启用映射 |
| `unknown_zone` | 映射填的区域在这台平台上不存在 | 在编码详情里加这块区域，或把映射的区域清空 |
| `not_in_shift` | 编码不在本班白名单 | 换编码，或让技师调整班次白名单 |
| `image_not_allowed` | 裁剪图不在允许目录内 | 在 `legacy.allowed_roots` 加目录（注意客户端与平台看到的路径要一致） |
| `image_not_found` | 文件不存在（已被清理/路径拼错） | 核对客户端的裁剪图目录与保留策略 |
| `image_empty` / `image_too_large` / `image_unreadable` | 空文件 / 超过上限 / 读失败 | 查磁盘、权限、`legacy.max_image_mb` |
| `crop_too_small` | 裁片太小 | 检查镜头倍率或 ROI |
| `crop_too_dark` / `crop_too_bright` / `crop_low_contrast` | 亮度/对比度不合格 | 检查光源、曝光、对焦 |
| `crop_unreadable` | 裁片无法解码 | 重新拍照，查传输 |
| `unknown_code` / `no_active_version` / `no_config` | 编码或版本配置不全 | 技师补绑定/发版/补 ROI |
| `predictor_unavailable` / `model_load_failed` | 模型加载不了 | 查 onnxruntime 与模型文件 |
| `maintenance` | 存储迁移中 | 等迁移完成 |
| `bad_prefix` / `missing_start` / `missing_images` / `bad_path` | 报文格式不对 | 确认客户端版本与请求模板 |
| `frame_invalid` | 分帧不匹配（例如客户端发 JSON 分帧但平台配 Newline） | 两边分帧改成一致 |

错误应答**故意不带 `Classification:`**：客户端会把它记成「异常」而不是 NG，原始文本留在
INI 的 `ROI_n_Response` 与 Excel 的「接受内容」里，便于现场判断是哪一步不对。

---

## 6. 与旧检测服务的差异（**实施必读**）

| 维度 | 旧检测服务 | 本平台兼容接口 |
|---|---|---|
| 判定 | 客户端按 OK 置信度自判 | **平台判定**，客户端阈值不再生效 |
| 灰区 | 无此概念 | 灰区对客户端表现为 **NG**，但结果行仍是 `gray` 并**进复核队列**，管理页可补判 |
| 去重 | 客户端本地 `文件+大小+mtime` | 平台按「编码+站位+图片 sha256」去重，重复请求直接回上次结论 |
| 门禁 | 无 | 裁片过小/过暗/过曝/低对比度会被拒（错误码见上） |
| 白名单 | 无 | 编码必须在当班白名单，否则 `not_in_shift` |
| 记录 | 只有客户端 INI/Excel | **同时**落平台：判定、裁片、复核、判例、统计都能在管理页看到 |
| 模型来源 | 客户端给的模型文件 | 平台按编码绑定的在用版本（客户端那个路径只用来**找编码**） |

最后一条是本质：**旧客户端里的「模型路径」现在只是一个查表键**。换模型只需在平台发版，
不用换客户端里的模型文件。

---

## 7. 验收清单

### 7.1 平台自检（建议每次升级后跑）

```powershell
cd F:\anomaly
.venv\Scripts\python.exe scripts\smoke_legacy_adaptor.py
```

脚本会在临时目录建库、起真服务、用 TCP 与 WebSocket 各打一次、查最近请求与试解析，
最后打印 `RESULT: PASS`。它不动你的正式数据。

### 7.2 现场接线（按顺序，每步通过再下一步）

| # | 步骤 | 通过标准 |
|---|---|---|
| 1 | 管理页「试解析」贴一条客户端真实报文 | `mapped: true`、编码正确、`in_shift: true` |
| 2 | 客户端点「连接」 | 客户端显示已连接；「最近请求」里没有新错误 |
| 3 | 放一张良品图 | INI 里该 VSN 段 `Result=OK`；管理页判定列表出现该图 |
| 4 | 放一张不良图 | `Result=NG`；平台上该结果可复核、可加判例 |
| 5 | 制造暗图 | INI 里 `ROI_n_Response` 出现 `ERROR: crop_too_dark`；管理页无新判定（被门禁拦下） |
| 6 | 重发同一张图 | 「最近请求」显示 `去重`，结论与首次一致 |

---

## 8. 故障排查

| 现象 | 先查 |
|---|---|
| 客户端「连接」失败 | `legacy.enabled` 是否开、服务是否重启过、端口是否被占、防火墙 |
| 客户端报「服务端返回 HTTP 响应」 | 端口填成了平台 HTTP 端口（如 8100）。旧协议是裸 TCP/WS，不是 HTTP |
| 每条都是「异常」+ `unmapped_model` | 映射没加，或路径填错（用「试解析」比对） |
| 每条都是「异常」+ `image_not_allowed` | `legacy.allowed_roots` 没加目录；或平台看到的路径与客户端发的不一致（UNC vs 盘符） |
| 分帧错乱/超时 | 两边分帧不一致：客户端 Newline ↔ `legacy.tcp_framing=Newline`；Custom 时核对分隔符 |
| 一切正常但管理页没有新结果 | 看「最近请求」的 `error`；`crop_*` 类错误不落判定（设计如此） |

---

## 9. 管理 API 速查

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/legacy/mappings` | 列出映射 |
| PUT | `/api/legacy/mappings` | 新增/更新（`model_path`、`code`、`station`、`active`、`note`） |
| DELETE | `/api/legacy/mappings/{id}` | 删除 |
| GET | `/api/legacy/status` | 开关、端口、分帧、允许目录、监听状态 |
| GET | `/api/legacy/recent?limit=20` | 最近请求（内存保留 50 条） |
| POST | `/api/legacy/probe` | 只解析+查映射：`{"request": "net:...#images:...#start"}` |

---

## 10. 安全须知

- 旧协议**没有令牌**（客户端不支持），安全边界只有两条：`legacy.bind` 绑到产线网卡 + `legacy.allowed_roots` 目录白名单。
- 不要把 `legacy.bind` 设成 `0.0.0.0` 又暴露在办公网/公网。
- 兼容接口会产生正常的判定记录（含裁片），因此同样受平台的裁片保留策略与审计约束。
