# 管理后台视觉：按 basecamp/DESIGN.md 重做

> **已被取代（2026-12-06）**：现用 [supabase 语汇](admin-style-supabase.md)。本文保留作为历史记录，
> 说明当时为什么这么定，以及踩过的坑（未提交时 `git checkout` 冲掉改动、第三方文件误删等）。

日期：2026-12-06
参考：`basecamp/DESIGN.md`（getdesign.md 对 basecamp.com 的第三方设计分析；文件按许可证要求保留
`analyzedBy / source / license` 三行，**不随仓库分发**——`basecamp/` 在 `.gitignore` 里，只留在工作区当参考）

范围：`aip/web/admin.html`、`aip/web/panel.html` 的**样式层**。
结构一行未动——14 条路由的渲染快照（`tests/web/ui-snapshots.json`）逐字节一致，这就是证据。

---

## 1. 从文档里取的六条规矩

| doc 概念 | 我们的落地 | 为什么 |
|---|---|---|
| 六种近白画布，一页一种纸色 | `body[data-page="quality"]{--canvas:#f5f9ff}` 等 6 组；组件一律不写死画布色 | 换"纸"不用改组件；同一套界面靠纸色区分作业面 |
| 只有一个动作色 | `--brand:#2377d2` 只给主按钮/链接/焦点环/当前导航 | 密集运维台上第二第三颜色会让人误判"哪个能点" |
| 标记笔黄是唯一最响的东西，但只用在别人的话上 | `--marker:#ffdc74` 只出现两次：空态的「下一步/怎么做」、编码详情的 next-step | 这两处正是系统对操作员说的话；标题不该喊 |
| 深度靠五层阴影 + 内嵌 ring，不画边框 | `--shadow-1/2/3` + `--edge`（`inset 0 0 0 1px`）；边框只留 1px hairline 作表格行分隔 | 边框会让密集表格变成"格子纸"，阴影让纸片浮起来又不占布局 |
| 两种等宽分工：归属信息 vs 界面控件 | 合并成一个 mono 栈，用于：表头、键名、计数徽章、标签、分数、快捷键 | 离线环境不引 webfont；"标签用等宽大写"这一条视觉上最出效果 |
| 流体字号，无字号断点；半径跟字号 | `font:max(14px,1.04vw)`、`h2:max(16px,1.15vw)`、`--radius:.75em` | 1400–1920 之间不再跳档；半径随字号自然放大 |

## 2. 与文档的有意偏差

| 偏差 | 原因 |
|---|---|
| Graphik → `system-ui/Segoe UI Variable`；Monaspace+Berkeley → 单一 `ui-monospace/Cascadia Mono` | 现场离线，不能引 webfont；中文界面本来就要落到系统字体 |
| 不留 `spacing.xxl`（6em = 91px）那种大留白 | 那是营销页的节奏；运维台要的是同屏信息密度，改在"纸片之间 14px、章节内 18/20px" |
| `.tag` 用 2.5px 角（印刷标签），不是胶囊 | 文档 `plan-badge` 也是 2.66px；胶囊在密集表格里太软 |
| OK 绿 / NG 红 保持高饱和（没降到 "信号色"） | 工位面板的判定横幅是产线要**一眼看到**的东西；这仍属于文档允许的"单用途信号" |
| 表头加 sticky + 悬停行底色 | 文档面向长文；我们是长表格，这两条是可用性必需的补充 |

## 3. 暗色

`color-scheme: light dark` + `light-dark()`；画布落 `#0b151b`、纸片 `#1b2930`、再压一层 `#131f25`，
标记笔黄自动翻成紫 `#5d4186`（文档的 `{colors.highlight-dark}`）。工位面板本来就是常亮深色终端，
直接用暗色这一套。

## 4. 验证方式（没有浏览器的情况下）

1. **结构快照**：`node scripts/web_snapshot.mjs` → 14 条路由逐字节一致（只改 CSS，HTML 不该动）
2. **CSS 静态体检**：`python scripts/check_admin_css.py`（已进 pytest）
   查括号配平、`//` 注释、未声明的 `var()`、字面量 `\n` —— 这些都是浏览器"静默丢规则"的坑
3. **样张**：`node scripts/web_preview.mjs` → `docs/designs/preview/admin-preview.html`
   真样式 + 真外壳 + 14 页真渲染拼成一个文件，双击就能看，不用起服务；切暗色改一行 `data-theme`

## 5. 没做

- `swagger.html`（FastAPI 自带的接口文档页）没改，它自带样式，改了会和 `/docs` 不一致
- 没有做字号断点、没有加第二强调色、没有给 `highlight-mark` 加圆角——这三条文档明令禁止
- 没有动布局（栅格、粘性表头、表单固定列宽都是原来的）；视觉改造不等于重新排版
