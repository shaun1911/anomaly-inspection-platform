# 管理页组件层（避免「改一处崩一处」）

对象：`aip/web/admin.html`（单文件、无构建、浏览器直连 FastAPI）
日期：2026-12-06
前置判断：**不引入框架**。OpenUI 那类「模型运行时生成 UI」与本项目的离线、确定性、可审计要求冲突（见对话记录），这里只做工程重构。

---

## 1. 病根

「改一处崩一处」不是因为文件大，是三个结构问题：

| # | 现象 | 后果 |
|---|---|---|
| 1 | 每页手写 `<table><caption><thead><tbody>`、筛选条、空态、分页条 | 24 个表格各写一遍；统一改（表头语义、空态文案）要翻遍 14 个页面，漏一个就是不一致 |
| 2 | 渲染字符串 + `$("id").onclick = …` 混在同一个函数里 | 模板一改 id，绑定静默失效或抛 `Cannot set properties of null`；渲染本身无法单独验证 |
| 3 | 没有回归网 | 改完只能靠手点，14 个页面 × 多种状态点不过来，于是"不敢改" |

## 2. 回归网（先有网，再动刀）

```powershell
# 与基线比较（重构时每次改完都跑）
node scripts/web_snapshot.mjs

# 确实要改界面（确认差异符合预期后）
node scripts/web_snapshot.mjs --write
```

原理：把 `admin.html` 的内联脚本抽出来，在 Node 里用最小 DOM 壳跑一遍；逐条路由调用 `route()`，
把 `#view` 的 innerHTML 拍下来，与 `tests/web/ui-snapshots.json` 比较。

- 数据来自 `scripts/web_fixtures.json`——由 `scripts/web_fixtures.py` 起临时库、播种、调**真接口**导出；
  手写假数据会漏字段，页面静默走进"加载失败"分支，快照就白测了
- 14 条路由，含 `#/code/AB-1`（配置页签）、`#/settings`（接入/存储/复核组）等变体
- 归一化只抹掉**时间与绝对路径**，并把 `>\s+<` 折叠（改缩进不算变化）；标签、属性、文本仍逐字节比较
- 已注册进 pytest（`tests/test_web_admin_smoke.py::test_render_snapshots_match_baseline`，无 node 则跳过），
  跑完整套件就会带上；单次约 80ms
- 自测过：把渲染文案改一个字，`#/review-history` 立刻报出首个差异位置

**它抓不到**：交互行为（点击、弹窗、键盘）、CSS 视觉、浏览器真实 API 差异。这些仍需人工过一遍，
但「结构回归」这一层从此不用靠眼睛。

## 3. 组件层契约

```js
ui.table(caption, heads, rows)      // caption + <thead> + <tbody>
ui.empty(text)                      // 空态，text 可含 HTML
ui.filterBar(children)              // 筛选条
ui.pager(prevId, nextId, page, pages, total)   // "第 n / m 页 · 共 k 条"

on(id, handler)      // 安全挂 onclick：缺元素时 console.warn，不抛
onAll(selector, handler)  // 批量挂，返回绑定数量（0 = 选择器与模板已对不上）
```

**硬约束**：组件必须产出与手写标记**完全一致**的 HTML。新增能力要改 HTML，就必须同时
`--write` 基线并在 PR 里说明差异——不允许"顺手美化"。

## 4. 已迁移（14 页全部扫过一遍）

| 页面 | 改动 | 结果 |
|---|---|---|
| `#/review-history` 复判记录 | filterbar/空态/表格/分页；5 处绑定 → `on/onAll` | 快照一致 |
| `#/feedback` 误判上报 | 同上（表格外包 `table-wrap` 保留） | 快照一致 |
| `#/workbench` 工作台 | 已加载模型表、常驻/待办/最近操作空态 | 快照一致 |
| `#/datasets` 数据集 | 筛选条/空态/表格/分页；8 处绑定 + 3 处 `onAll` | 快照一致 |
| `#/blind` 抽检批次 | 筛选条/空态/表格 | 快照一致 |
| `#/blind/{id}` 盲判 | 全判完空态、逐件对照表 | 快照一致 |
| `#/training` 训练与发布 | 任务表/分页/两个空态/模型版本表 | 快照一致 |
| `#/system` 系统 | 站位表/审计表/筛选条/空态/分页（gap=12） | 快照一致 |
| `#/catalog` 编码与模型 | 3 表（行体提到变量）+ 3 空态 + 2 筛选条 + 分页 | 快照一致 |
| `#/code/{code}` 编码详情 | 区域表、最近判定表、ROI/阈值历史表、3 空态 | 快照一致 |
| `#/settings` 设置 | 旧协议映射表 + 两个筛选条 | 快照一致 |
| `#/cases` 判例库 | 空态（表格见下） | 快照一致 |
| `#/quality` 复核队列 | 空态（表格见下） | 快照一致 |

`ui.*` 现有 **53 处调用**。`ui.pager` 多一个 `gap`（默认 10，系统页 12）——唯一为兼容现有页面加的开关。

### 刻意没进组件层的 4 张表

| 位置 | 为什么 |
|---|---|
| `#/quality` 暂缓件 | `<tbody id="skippedRows">` 由 `paint()` 命令式填，`ui.table` 表达不了自定义 tbody |
| `#/settings` 配置项 | 同上，`<tbody id="setRows">` 后续按 id 筛选 |
| `#/cases` 判例列表 | 表头第一格是 `<input type="checkbox">`（全选），不是文本列 |
| 静态 `<table>`（快捷键、数据集成员/变化） | 纯 HTML，不经 JS 渲染 |

要把它们也收进来，得给 `ui.table` 加「自定义 tbody / 表头 HTML」两个逃生口。判断标准：
**同一形状有 ≥2 个调用点才抽**，为一个点加两个参数不划算。

## 5. 迁移配方（以后新增页面照这个做）

0. **每改完一页立刻提交**（快照绿 + 测试绿）。这一轮踩过：改到一半做变异验证，随手
   `git checkout -- aip/web/admin.html` 把未提交的 5 个页面改动一起冲掉了，只能重做。
1. 跑 `node scripts/web_snapshot.mjs` 确认基线是绿的
2. 找出该页的 `<table><caption…<thead>…<tbody>${rows}</tbody></table>`，把行体提成 `const rows = …map(…).join("")`
3. 表格/空态/筛选条/分页条换成 `ui.*`；**表头文字逐字照抄**
4. 把 `$("id").onclick = fn` 换成 `on("id", fn)`；`document.querySelectorAll(sel).forEach` 换 `onAll(sel, …)`
   顺带去掉 `if ($("x"))` 这种守卫（`on` 已处理）
5. 再跑快照：PASS 才算完成；FAIL 看首个差异位置，通常是自己手滑改了文案或漏了一个 `scope="col"`

## 6. 静态检查：id 引用必须存在

`tests/test_web_admin_smoke.py::test_element_ids_referenced_exist`

JS 里 `$("x")` / `on("x", …)` 引用的 id，必须在 HTML 或模板字符串里真的出现过
（`pageSizeSelect` / `ui.pager` 生成的动态 id 按调用点补进已知集合）。

这拦的是「改了模板 id、忘了改代码」——也就是这次重构最主要的风险。自测过：把
`id="rh_query"` 改名，测试立刻列出 `rh_query` 找不到；改回来即绿。

## 7. 这一轮**没有**做的事（说清楚，免得以为漏了）

- **62 处 `$("id").onclick =` 没有逐个换 `on()`**：只改了已重构页面的部分。原因：换与不换，
  页面 HTML 不变，快照也测不到；而逐个改 62 处的手滑风险高于收益。真正的兜底是
  ① `route()` 的 try/catch（缺元素→页面级错误提示，不是白屏）② 上面那条 id 静态检查。
  以后动到哪个页面，顺手把该页的 `onclick` 换成 `on()` 即可。
- **没做视觉与文案调整**：这一轮只动结构，像素级不变。
- **交互行为没有自动化覆盖**：快照测的是渲染结果，点击/弹窗/快捷键仍需人工过一遍。

## 8. 明确不做

- 不引入 React/Vue/构建链：现场部署是"浏览器打开一个文件"，构建链会让部署、排障、离线都变复杂
- 不拆成多个 JS 文件（除非同时改服务端静态路由）：单文件是当前部署契约
- 不改视觉：这一轮只动结构，样式与文案一律照旧；视觉改造是另一件事，走 `hallmark` 那条线
- 不为"未来可能用到"加参数：`ui.*` 的每个可选行为都必须有当前页面在用
