# 工位客户端对接说明（供应商版）

> 读者：负责开发工位客户端的供应商工程师。
> 平台服务端地址、站位令牌由甲方在联调前提供。接口的权威定义以服务端 `/docs`（OpenAPI）为准，本文说明**流程与约束**。

---

## 1. 分工边界

| 角色 | 负责 |
|---|---|
| 工位客户端（供应商） | 扫码换型、按 ROI 裁图、上传判定、展示结论、NG/灰区提示人工复核、断网缓存与重放 |
| 平台服务端（甲方） | 型号解析、入口守门、判定、证据落库、复核队列、训练与版本、审计 |

客户端**不承担**：模型推理、版本选择、阈值判断、复核结论裁决。这些一律以服务端返回为准。

---

## 2. 一次完整循环

```
① 换型   GET  /station/config?code=<编码>
           ↓ 成功：拿到 model_version_id / roi_rect / roi_rev
② 拍照   本地按 roi_rect 裁剪（像素坐标，与 roo_rect 宽高一致）
③ 推图   POST /infer?sync=1  (multipart: code, station, part_no, batch_no, image)
           ↓ 200 {status:"done", result:{label,score}}
           （节拍紧用 sync 一次往返；也可用 POST /infer 拿 202 + GET /infer/{job_id} 轮询）
⑤ 处置   ok   → 放行
          ng   → 拦下，等人工
          gray → 提示"需人工确认"，等人工
⑥ 心跳   POST /station/heartbeat   （建议 10s 一次）
```

复核结论由服务端队列统一管理（`GET /review/pending?station=...` → `POST /review/{id}/confirm`），
客户端只做展示与录入入口，不自行判定。

---

## 3. 接口契约

### 3.1 通用

| 项 | 要求 |
|---|---|
| 协议 | HTTP/1.1，纯内网 |
| 鉴权 | `X-Station-Token: <令牌>`（甲方在「设置 → 接入」生成后提供；未配置时可省略） |
| 编码 | UTF-8；`Content-Type: multipart/form-data` |
| 超时 | 建议连接 5s、读 30s |
| 重试 | 见 §5，**必须带相同 `Idempotency-Key`** |

错误统一返回：

```json
{"error_code": "crop_too_small", "message": "裁片过小", "action": "检查镜头倍率或 ROI 设置"}
```

`action` 是给人看的下一步，客户端应优先展示它。

### 3.2 换型

`GET /station/config?code=AB-1234-01`

成功：

```json
{
  "code": "AB-1234-01",
  "model_version_id": 2,
  "version_no": 2,
  "roi_rect": [0, 0, 512, 512],
  "roi_rev": 1
}
```

| 状态码 | error_code | 客户端动作 |
|---|---|---|
| 401 | `bad_station_token` | 检查令牌配置，提示联系技师 |
| 403 | `not_in_shift` | 该编码不在本班白名单，提示换件或联系技师 |
| 409 | `no_binding` / `no_active_version` | 该编码无可用模型，提示联系技师 |
| 410 | `code_inactive` / `code_archived` | 编码已停用/归档，禁止换型 |
| 422 | `no_config` | 版本缺 ROI 配置，提示联系技师 |

### 3.3 推图

`POST /infer`

| 字段 | 必填 | 说明 |
|---|---|---|
| `code` | 是 | 产品编码 |
| `station` | 是 | 站位名（甲方约定的固定值） |
| `part_no` | 视配置 | 件号，追溯用；甲方可开启强制 |
| `batch_no` | 视配置 | 批次，按批统计用；甲方可开启强制；只允许字母数字与 `. _ - /` |
| `image` | 是 | 裁片，PNG/JPEG |

请求头：`Idempotency-Key: <每次上传唯一>`、`X-Station-Token`（如启用）。

成功（异步，默认）：`202 {"job_id": 123, "status": "done", "model_version_id": 2, "roi_rev": 1}`

成功（同步，`?sync=1`）：HTTP **200**，一次返回完整结果：

```json
{
  "job_id": 123,
  "status": "done",
  "code": "AB-1234-01",
  "part_no": "P-20261114-0001",
  "batch_no": "2026-11-B01",
  "model_version_id": 2,
  "roi_rev": 1,
  "result": {"id": 456, "score": 0.643, "label": "ng", "boxes": null},
  "decision": {"action": "block", "human_required": false}
}
```

**客户端只认 `decision.action`，不要自己判断 label**：

| action | 含义 | 客户端动作 |
|---|---|---|
| `pass` | 自动放行（label=ok） | 继续生产 |
| `block` | 自动拦下（label=ng） | 停件/剔除，不打扰人 |
| `review` | 灰区，需人工确认 | 弹确认框或提示走复核队列 |

`decision.human_required=true` 时界面必须等人处理；`reason` 目前为 `gray_review` / `gray_stop`。
灰区走"队列"还是"直接拦停"由甲方在「设置 → 复核 → 灰区处理方式」决定，客户端不用改代码。
同步模式与异步共用同一套校验、幂等与模型缓存；重复幂等键返回同一 `job_id` 且 `duplicate: true`。

常见错误：

| 状态码 | error_code | 含义 | 客户端动作 |
|---|---|---|---|
| 401 | `bad_station_token` | 令牌错误 | 停止推图，报修 |
| 400 | `missing_part_no` / `missing_batch_no` | 缺少追溯字段 | 补采后重发 |
| 400 | `batch_invalid` | 批次字符不合法 | 纠正批次号 |
| 422 | `crop_too_small` | 裁片 < 32px | 检查镜头/ROI |
| 422 | `crop_too_dark` / `crop_too_bright` | 亮度越界 | 检查光源 |
| 422 | `crop_low_contrast` | 无纹理 | 检查对焦/镜头遮挡 |
| 422 | `crop_roi_mismatch` | 裁片宽高与 ROI 不一致 | **按 ROI 重新裁剪** |
| 403 | `not_in_shift` | 不在白名单 | 提示换件 |
| 409 | `no_binding` / `no_active_version` / `no_config` | 型号未就绪 | 提示联系技师 |
| 409 | `code_inactive` / `code_archived` | 编码不可用 | 禁止推图 |

### 3.4 取结果

`GET /infer/{job_id}`

```json
{
  "job_id": 123,
  "status": "done",
  "code": "AB-1234-01",
  "part_no": "P-0001",
  "batch_no": "B-2026-11-01",
  "result": {"id": 456, "score": 0.643, "label": "ng", "boxes": null}
}
```

- `label` 三态：`ok` 放行 / `gray` 人工确认 / `ng` 拦截；
- `status != done` 时继续轮询；超过 30s 未完成按"服务异常"处理；
- 展示裁片可用 `GET /results/{result_id}/image`。

### 3.5 复核

| 接口 | 用途 |
|---|---|
| `GET /review/pending?station=<站位>&limit=20` | 本单位待复核列表 |
| `POST /review/{result_id}/confirm` `{verdict, note?, confirmed_by}` | 提交人工结论 |
| `POST /review/{result_id}/claim` `{actor}` | 领取（多人协作时防重复） |

规则：**NG / 灰区必须人工确认**；客户端不得把 `gray` 直接当 `ok` 放行。

### 3.6 心跳

`POST /station/heartbeat` `{station, config_rev}`，建议 10s 一次。服务端据此展示站位在线状态。

---

## 4. 图像要求

| 项 | 要求 |
|---|---|
| 格式 | PNG 或 JPEG |
| 尺寸 | **必须等于 ROI 宽高**（服务端容差默认 ±8px，可配） |
| 最小边长 | 32px |
| 亮度均值 | 10–245（0–255） |
| 对比度（灰度标准差） | ≥ 5 |
| 文件大小 | ≤ 20MB |

裁剪坐标：`roi_rect = [x1, y1, x2, y2]`，原图像素坐标，左上角为原点。

---

## 5. 幂等、重试与离线

**幂等键规则**：每次"拍照上传"生成一个 UUID，**重试必须复用同一个键**。

```
上传 → 等待超时 → 用同一 Idempotency-Key 重发
     → 服务端返回相同 job_id（duplicate: true）→ 继续轮询
```

- 不要用"件号"当幂等键——同一件可以有多张图（多拍）；
- 同一张图重复上传也会被服务端按图片 sha256 去重。

**离线**：本地队列缓存待传任务，恢复后按顺序重放；服务端不保证顺序语义，
但幂等键保证不会重复落库。断网期间**不得**用本地规则替代判定结果放行。

---

## 6. 服务端强制 vs 客户端信任（控制边界）

| 控制点 | 谁保证 | 说明 |
|---|---|---|
| 编码是否存在/启用/归档 | **服务端** | 403/410 拦截 |
| 本班白名单 | **服务端** | 配置文件，换班可改 |
| 型号是否有模型与 ROI/阈值 | **服务端** | 409/422 |
| 裁片尺寸与 ROI 一致 | **服务端** | ±8px 容差，超差拒绝 |
| 图片可用性（小/暗/无纹理） | **服务端** | 入口守门 |
| 判定与阈值 | **服务端** | 客户端不得本地判定 |
| 复核状态机（领取/暂缓/确认） | **服务端** | 并发领取冲突返回 409 |
| 幂等与去重 | **服务端** | 键 + 图片 sha256 |
| 站位身份 | 共享令牌（`X-Station-Token`） | 见残余风险 |
| 裁剪框是否真的对应 ROI | **客户端** | 服务端只能校验尺寸，无法校验内容 |
| 件号/批次是否真实 | **客户端** | 建议甲方开启强制项，但仍依赖客户端如实上报 |

**残余风险（甲方已知并接受）**

1. **共享令牌不是按站位签发**：一个站位泄露令牌会影响全部。v1.1 计划按站位独立令牌；
2. **裁剪内容不可验证**：客户端可能裁错区域，服务端只能发现尺寸异常；
3. **件号/批次真实性**：服务端只做格式校验，重复/伪造需靠 MES 对账。

---

## 7. 联调与交付自测清单

供应商交付前必须自测通过：

- [ ] 用错误令牌调用 `/station/config` 与 `/infer` → 均返回 401；\n- [ ] 甲方在「设置 → 接入」点「生成」得到令牌，复制填入客户端后连通；
- [ ] 未开启强制项时，缺 `part_no`/`batch_no` 仍可推图；开启后返回 400；
- [ ] 推一张 8×8 图 → 422 `crop_too_small`，客户端展示 `action` 文案；
- [ ] 推一张宽高与 ROI 不符的图 → 422 `crop_roi_mismatch`；
- [ ] 同一 `Idempotency-Key` 连发两次 → 返回同一 `job_id`，且 `duplicate: true`；
- [ ] 轮询 1s 间隔、30s 超时逻辑生效；
- [ ] 断网 30s 后恢复 → 队列重放，无重复记录；
- [ ] `gray` 不会被客户端自动放行；
- [ ] 心跳 10s 一次，服务端"系统"页可见该站位在线。

---

## 8. 变更与版本

- 服务端接口向后兼容；新增字段不破坏客户端；
- 删除/改名字段会提前一个版本通知，并在 `/docs` 标注 deprecated；
- 客户端应在启动时拉取 `GET /health` 与 `/docs` 做连通性与版本确认。

---

## 9. 误判上报与改判

工位发现服务端结论错误（例如放行了实际 NG、或拦下了实际 OK）时，除直接复核外，可以上报误判。

### 9.1 上报（客户端）

```
POST /station/misjudge
X-Station-Token: <令牌>
Content-Type: application/json

{
  "result_id": 123,
  "expected_verdict": "ng",      // 现场认为应该是 ok / ng
  "reason_code": "漏检",          // 可选：漏检/误报/划伤/其他
  "note": "现场看到端子划伤",
  "station": "S1",
  "reported_by": "张三"
}
```

响应 `201 {"id":1,"status":"open"}`。

约束：

- 同一个结果只能有一条待处理上报，重复上报返回 `409 feedback_open`；
- 已处理（接受/驳回）后可以再次上报，会重新进入待处理；
- 上报不直接改判，必须由后台处理。

### 9.2 后台处理（甲方）

- `GET /api/feedback?status=open`：待处理列表；
- `POST /api/feedback/{id}/handle`：

```json
{"action":"accept","handled_by":"admin","create_case":true,"note":"确认漏检"}
```

- `accept`：把结果改成上报结论，写 `review.confirm` 审计；`create_case=true` 时同时生成判例；
- `reject`：保留原结论，写上驳回原因。

### 9.3 客户端建议

- 在结果页放「误判上报」按钮，只在 `ok`/`ng` 且未复核时显示；
- 理由下拉建议复用平台「设置 → 理由预设」；
- 上报成功提示"已提交，等待后台处理"，不要本地改判；
- 若客户端已实现直接复核，仍保留上报入口，二者语义不同：
  - **复核**：处理 pending/gray 件；
  - **误判上报**：对已判定结果提出异议，由后台决定是否改判并沉淀判例。

---

## 10. ROI 按“编码 + 站位”管理（2026-11-18）

ROI 统一放服务端，客户端不本地维护。换型请求带上站位：

```
GET /station/config?code=<编码>&station=<站位>
```

响应新增：

```json
{
  "roi_rect": [0, 0, 280, 400],
  "roi_rev": 2,
  "roi_source": "code+station"   // code+station | code | version
}
```

优先级：

1. 编码 + 具体站位；
2. 编码默认（station 留空管理的那条）；
3. 模型版本 ROI（旧数据兜底）。

管理接口（管理端）：

```
GET  /api/codes/{code}/roi-profiles
PUT  /api/codes/{code}/roi-profiles
     {station:"S1", roi_rect:[0,0,280,400], note:"S1 工装基准"}
```

每次保存产生新 rev，旧值保留并写审计。工装调整不再需要重新训练/发布模型。

客户端只需要：

- 换型时传 `station`；
- 按返回的 `roi_rect` 裁剪；
- 在界面显示 `roi_source`，便于排障。

## 11. 多区域（一个产品多块 ROI，2026-12-04）

一个工位经常不止一块 ROI，而且不同产品的 ROI 集合不同。v17 起 `/station/config` 增加
`rois` 数组，**一个编码一个模型、多块区域分别裁剪分别判定**（不拆编码、不拆模型）。

```json
{
  "code": "VPTXDF-18B955-CP",
  "rois": [
    {"key": "z1", "name": "端面", "rect": [10, 20, 210, 140]},
    {"key": "z2", "name": "内孔", "rect": [240, 20, 420, 140]}
  ],
  "roi_rect": [10, 20, 210, 140],   // 仍返回 = 第一个区域，老客户端不用改
  "roi_rev": 3,
  "roi_source": "code+station"
}
```

客户端处理建议：

1. 有 `rois` 就逐个裁剪、逐个推图；
2. 推图时带 `zone=<key>`：`POST /infer?sync=1`（multipart 增加 `zone` 字段）；
3. 同一件的多个区域结论**在客户端汇总**：任一区域 NG → 整件 NG（与 INI 的 `Result` 一致）；
4. 没有 `rois` 时按 `roi_rect` 走单区域，行为与以前完全一致。

服务端行为：

- 判定仍然由平台给出，客户端不自判；
- 结果表记 `zone_key`，返回体 `result.zone` 带上区域；
- 幂等键会附加区域（同一张裁片在两块区域下是两个判定）；
- `zone` 写错返回 422 `unknown_zone`；
- 阈值仍按版本走（**不按区域**）；区域只决定「裁哪块」。

管理接口（管理端）：

```
GET    /api/codes/{code}/roi-zone-sets        // 所有站位的当前区域代
GET    /api/codes/{code}/roi-zones?station=S1 // 某站位当前区域代
PUT    /api/codes/{code}/roi-zones            // 整代替换
       {station:"S1", zones:[{key:"z1",name:"端面",rect:[10,20,210,140]}, ...], note:"工装改版"}
DELETE /api/codes/{code}/roi-zones?station=S1 // 撤销，该站位回退上一级
```

- 整代替换 = 新 rev，旧代保留可追（审计里存整代内容）；
- 保存时会把**第一个区域**同步写进旧的单框接口（`/roi-profiles`），老脚本读到的仍是一个框；
- 撤销后按「编码+站位 → 编码默认 → 版本 ROI」回退；
- 区域键限制 `[A-Za-z0-9_.-]{1,32}`，一个站位最多 20 块。
