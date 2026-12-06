#!/usr/bin/env node
// 生成「样式样张」：把 admin.html 的真样式 + 真外壳（导航/顶栏）+ 逐页渲染结果
// 拼成一个单独的 HTML 文件，双击就能看，不需要起服务、不需要登录。
//
//   node scripts/web_preview.mjs
//   → docs/designs/preview/admin-preview.html
//
// 数据来自 scripts/web_fixtures.json（真接口导出），所以样张里的行列和线上一致。

import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const ROOT = path.resolve(import.meta.dirname, "..");
const ADMIN = path.join(ROOT, "aip/web/admin.html");
const OUT = path.join(ROOT, "docs/designs/preview/admin-preview.html");

const html = fs.readFileSync(ADMIN, "utf8");
const style = [...html.matchAll(/<style>([\s\S]*?)<\/style>/g)].map((m) => m[1]).sort((a, b) => b.length - a.length)[0];
if (!style) throw new Error("admin.html 没有 <style>");

// 外壳：从 <body> 到 <main ...> 之前（导航栏 + 顶栏），以及 </main> 之后的尾巴（toast 容器）
const bodyStart = html.indexOf("<body>") + "<body>".length;
const mainStart = html.indexOf("<main");
const shellTop = html.slice(bodyStart, mainStart);
const toastMatch = html.match(/<div id="toasts"[^>]*><\/div>/);

const rendered = JSON.parse(execFileSync(process.execPath, [path.join(ROOT, "scripts/web_snapshot.mjs"), "--dump"], { cwd: ROOT, encoding: "utf8" }));

const ORDER = [
  "#/workbench", "#/catalog", "#/code/AB-1", "#/quality", "#/review-history",
  "#/feedback", "#/cases", "#/datasets", "#/blind", "#/blind/1",
  "#/training", "#/system", "#/settings", "#/wizard",
];

const TITLE = {
  "#/workbench": "工作台（薄荷纸）",
  "#/catalog": "编码与模型（淡紫纸）",
  "#/code/AB-1": "编码详情 · 概览（淡紫纸）",
  "#/quality": "复核队列（天蓝纸）",
  "#/review-history": "复判记录（天蓝纸）",
  "#/feedback": "误判上报（淡玫瑰纸）",
  "#/cases": "判例库（淡桃纸）",
  "#/datasets": "数据集（淡桃纸）",
  "#/blind": "抽检批次（薄荷纸）",
  "#/blind/1": "盲判（薄荷纸）",
  "#/training": "训练与发布（中性纸）",
  "#/system": "系统（中性纸）",
  "#/settings": "设置（中性纸）",
  "#/wizard": "新建向导（薄荷纸）",
};

const pages = ORDER.filter((route) => rendered[route]).map((route) => {
  const page = route.replace(/^#\//, "").split("/")[0].replace(/-([a-z])/g, (_, c) => c.toUpperCase());
  return `<hr class="pv-cut">
<div class="pv-label"><span>${TITLE[route] || route}</span><code>${route}</code></div>
<div class="shell" data-page-label="${route}"><main data-page="${page}">${rendered[route]}</main></div>`;
});

const doc = `<!doctype html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AIP 管理后台 · 样式样张（Basecamp 语汇）</title>
<style>
${style}
/* 样张自己的排版：一页一样张，只看纸色与纸片的关系 */
html,body{background:var(--canvas)}
.pv-head{max-width:1100px;margin:0 auto;padding:40px 24px 8px}
.pv-head h1{font-size:max(26px,2.2vw);margin:0 0 8px;letter-spacing:-.0225em}
.pv-head p{color:var(--t2);margin:0 0 4px;font-size:14px}
.pv-head .pv-legend{display:flex;gap:14px;flex-wrap:wrap;margin-top:16px;font-family:var(--mono);font-size:11px;text-transform:uppercase;letter-spacing:.08em;color:var(--t3)}
.pv-head .pv-legend i{display:inline-block;width:22px;height:10px;margin-right:6px;vertical-align:-1px;box-shadow:inset 0 0 0 1px var(--edge)}
.pv-cut{border:0;border-top:1px dashed var(--g3);margin:36px 0 0}
.pv-label{display:flex;align-items:baseline;gap:12px;max-width:1400px;margin:14px auto 0;padding:0 24px}
.pv-label span{font-weight:600;letter-spacing:-.01875em}
.pv-label code{font-family:var(--mono);font-size:11px;color:var(--t3)}
.shell[data-page-label]{min-height:0;grid-template-columns:196px 1fr}
.shell[data-page-label] main{grid-column:1 / -1}
</style>
</head>
<body>
${toastMatch ? toastMatch[0] : ""}
<div class="pv-head">
  <h1>管理后台样式样张 · Basecamp 语汇</h1>
  <p>同一套组件，换的是纸色：六种近白画布按页面轮换，动作只有一种蓝，深度靠五层纸叠阴影 + 内嵌细边，表头与键名用等宽大写。</p>
  <p>标记笔黄只出现在「下一步 / 怎么做」这类系统对操作员说的话上；暗色模式下它会翻成紫。</p>
  <div class="pv-legend">
    <span><i style="background:#f5faf6"></i>薄荷</span>
    <span><i style="background:#fcf7ff"></i>淡紫</span>
    <span><i style="background:#f5f9ff"></i>天蓝</span>
    <span><i style="background:#fff9f5"></i>淡桃</span>
    <span><i style="background:#fef3f3"></i>淡玫瑰</span>
    <span><i style="background:#f6f6f6"></i>中性</span>
  </div>
  <p style="margin-top:14px;font-size:13px">切暗色：把上面这行的 <code>data-theme="light"</code> 改成 <code>"dark"</code>（或跟着系统走用 <code>"auto"</code>）。</p>
</div>
${pages.join("\n")}
</body>
</html>
`;

fs.mkdirSync(path.dirname(OUT), { recursive: true });
fs.writeFileSync(OUT, doc, "utf8");
console.log(`样张: ${path.relative(ROOT, OUT)}（${pages.length} 页，${(doc.length / 1024).toFixed(0)} KB）`);
