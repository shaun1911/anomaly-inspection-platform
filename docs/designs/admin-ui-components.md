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

## 4. 已迁移

| 页面 | 改动 | 结果 |
|---|---|---|
| `#/review-history` 复判记录 | filterbar/空态/表格/分页 → `ui.*`；5 处绑定 → `on/onAll` | 快照一致 |
| `#/feedback` 误判上报 | 同上（表格外包 `table-wrap` 保留） | 快照一致 |
| `#/workbench` 工作台 | 已加载模型表、常驻/待办空态、最近操作空态 → `ui.*` | 快照一致 |
| `#/datasets` 数据集 | 筛选条/空态/表格/分页 → `ui.*`；8 处绑定 + 3 处 `onAll` | 快照一致 |
| `#/blind` 抽检批次 | 筛选条/空态/表格 → `ui.*` | 快照一致 |
| `#/blind/{id}` 盲判 | 全判完空态、逐件对照表 → `ui.*` | 快照一致 |
| `#/training` 训练与发布 | 任务表/分页/两个空态/模型版本表 → `ui.*` | 快照一致 |
| `#/system` 系统 | 站位表/审计表/筛选条/空态/分页（gap=12）→ `ui.*` | 快照一致 |

8/14 页已收口。`ui.pager` 多一个 `gap` 参数（默认 10，系统页 12）——这是唯一为兼容现有页面加的开关。

## 5. 迁移配方（剩下的页面照这个做）

1. 跑 `node scripts/web_snapshot.mjs` 确认基线是绿的
2. 找出该页的 `<table><caption…<thead>…<tbody>${rows}</tbody></table>`，把行体提成 `const rows = …map(…).join("")`
3. 表格/空态/筛选条/分页条换成 `ui.*`；**表头文字逐字照抄**
4. 把 `$("id").onclick = fn` 换成 `on("id", fn)`；`document.querySelectorAll(sel).forEach` 换 `onAll(sel, …)`
   顺带去掉 `if ($("x"))` 这种守卫（`on` 已处理）
5. 再跑快照：PASS 才算完成；FAIL 看首个差异位置，通常是自己手滑改了文案或漏了一个 `scope="col"`

## 6. 剩余页面（按优先级）

| 页面 | 表/条数 | 备注 |
|---|---|---|
| `#/quality` 复核队列 | 1 表 + 分组筛选 + 暂缓件表 | 最常用，改动风险最高，最后做；键盘快捷键也在这页 |
| `#/cases` 判例库 | 1 大表 + 批量操作条 | 交互最多（勾选、批量入数据集） |
| `#/catalog` 编码与模型 | 3 表 + 3 空态 + 页签 | 页签状态在 `catalogState` |
| `#/settings` 设置 | 2 表（设置项 / 旧协议映射） | 29KB HTML，改动收益大但需逐组验证 |
| `#/code/AB-1` 配置页签 | 3 表（区域/历史/阈值） | 区域行编辑器是命令式 DOM，单独处理 |

`#/datasets`、`#/blind`、`#/blind/1`、`#/training`、`#/system`、`#/workbench`、`#/feedback`、`#/review-history` 已完成。

## 7. 明确不做

- 不引入 React/Vue/构建链：现场部署是"浏览器打开一个文件"，构建链会让部署、排障、离线都变复杂
- 不拆成多个 JS 文件（除非同时改服务端静态路由）：单文件是当前部署契约
- 不改视觉：这一轮只动结构，样式与文案一律照旧；视觉改造是另一件事，走 `hallmark` 那条线
- 不为"未来可能用到"加参数：`ui.*` 的每个可选行为都必须有当前页面在用
