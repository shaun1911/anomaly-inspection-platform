# 流程图（archify 生成）

本目录的 `.html` 是**生成物**，已在 `.gitignore` 里挡掉（单文件约 0.8 MB，不适合进仓库）。
仓库里只留可再生成的源与交付回执：

| 文件 | 是什么 |
|---|---|
| `*.workflow.json` / `*.architecture.json` | 图源（archify 的 candidate，手写维护） |
| `*.delivery.json` / `*.finalize-summary.json` | 交付回执：校验、渲染、真实浏览器检查的结论 |

## 现有的图

| 文件 | 内容 |
|---|---|
| `platform-workflow.html` | 功能逻辑总览：现场 → 解析裁切 → 推理判定 → 门禁复核 → 事实存证 → 训练发布 → 回到工位 |
| `usage.html` | 使用路径 |
| `system.html` | 系统架构 |

## 重新生成

archify 放在工作区的 `.tools/archify`（同样不进仓库；需要时从 <https://github.com/tt-a1i/archify> 取，Apache-2.0）。

```powershell
# 1) 确认工具可用
node .tools\archify\archify\bin\archify.mjs doctor

# 2) 生成（源 → HTML，含校验 + 真实浏览器检查）
node .tools\archify\archify\bin\archify.mjs finalize workflow `
  docs\diagrams\platform-workflow.workflow.json `
  docs\diagrams\platform-workflow.html --quality showcase --json
```

`ok:true` 且 `gates` 四项（validate / deliver / check / browser-check）全为 `pass` 才算成功；
失败时按 `diagnostics[].supportedFixes` 改源 JSON，再跑一次即可（不要手改 HTML）。

## 改图的约束

源 JSON 是事实来源：泳道、节点、边都由它定义。改完必须重新走上面的命令——
手改 HTML 会在下一次生成时被覆盖，且丢了回执。
