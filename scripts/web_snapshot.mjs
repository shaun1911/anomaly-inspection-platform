#!/usr/bin/env node
// admin.html 渲染快照：把内联脚本抽出来，在 Node 里用最小 DOM 壳跑一遍，逐页把
// `#view` 的 innerHTML 拍成快照。用于「不改行为的重构」——重构前后必须逐字节一致。
//
//   node scripts/web_snapshot.mjs           # 与基线比较（CI/重构时用）
//   node scripts/web_snapshot.mjs --write   # 重写基线（确实要改界面时）
//
// 依赖 scripts/web_fixtures.json（真接口导出的数据，见 scripts/web_fixtures.py）。

import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";

const ROOT = path.resolve(import.meta.dirname, "..");
const ADMIN = path.join(ROOT, "aip/web/admin.html");
const FIXTURES = path.join(ROOT, "scripts/web_fixtures.json");
const BASELINE = path.join(ROOT, "tests/web/ui-snapshots.json");

const ROUTES = [
  "#/workbench",
  "#/wizard",
  "#/catalog",
  "#/quality",
  "#/review-history",
  "#/feedback",
  "#/cases",
  "#/datasets",
  "#/blind",
  "#/blind/1",
  "#/training",
  "#/system",
  "#/settings",
  "#/code/AB-1",
];

const write = process.argv.includes("--write");
const dump = process.argv.includes("--dump");

function extractScript(html) {
  const blocks = [...html.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/g)].map((m) => m[1]);
  if (!blocks.length) throw new Error("admin.html 里没有 <script>");
  return blocks[blocks.length - 1];
}

/** 与数据/时间有关的噪声归一化：快照只该反映「结构有没有变」。
 *  空白不敏感（>`   <` 折叠），这样抽组件时改缩进不会误报；属性、标签、文本仍逐字节比较。 */
function normalize(html) {
  return String(html)
    .replace(/\d{4}-\d{2}-\d{2}T[\d:.]+Z/g, "<ISO>")
    .replace(/\d{4}-\d{2}-\d{2}/g, "<DATE>")
    .replace(/\b\d{2}:\d{2}:\d{2}\b/g, "<TIME>")
    .replace(/\d{4}-W\d{2}/g, "<WEEK>")
    .replace(/\d+\s*(秒|分钟|小时|天)/g, "<AGE>")
    .replace(/\d+\s*分(?![钟])/g, "<AGE>")
    .replace(/aip-[0-9a-f]{32}/gi, "<TMP>")
    .replace(/>\s+</g, "><")
    .replace(/[ \t]{2,}/g, " ")
    .trim();
}

function buildSandbox(fixtures) {
  const writes = new Map();

  class El {
    constructor(id = "", tag = "div") {
      this.id = id;
      this.tagName = tag.toUpperCase();
      this.dataset = {};
      this.style = {};
      this.children = [];
      this.files = [];
      this.hidden = false;
      this.disabled = false;
      this.open = false;
      this.value = "";
      this.checked = false;
      this.textContent = "";
      this.className = "";
      this.parentNode = null;
      this.classList = {
        add() {},
        remove() {},
        toggle() {},
        contains() {
          return false;
        },
      };
    }
    get innerHTML() {
      return writes.get(this.id) ?? "";
    }
    set innerHTML(value) {
      writes.set(this.id, String(value));
    }
    get parentElement() {
      return el(`${this.id}::parent`);
    }
    setAttribute() {}
    getAttribute() {
      return null;
    }
    removeAttribute() {}
    addEventListener() {}
    removeEventListener() {}
    appendChild() {}
    insertBefore() {}
    removeChild() {}
    remove() {}
    replaceWith() {}
    querySelector(sel) {
      // 浏览器里这些选择器都能命中；返回一个可写壳，避免「null 上设属性」把页面带进错误分支
      return el(`${this.id}::${sel}`);
    }
    querySelectorAll() {
      return [];
    }
    closest() {
      return null;
    }
    contains() {
      return false;
    }
    matches() {
      return false;
    }
    focus() {}
    blur() {}
    select() {}
    click() {}
    reset() {}
    showModal() {}
    close() {}
    scrollIntoView() {}
    getBoundingClientRect() {
      return { top: 0, left: 0, width: 0, height: 0, bottom: 0, right: 0 };
    }
  }

  const elements = new Map();
  const el = (id, tag) => {
    if (!elements.has(id)) elements.set(id, new El(id, tag));
    return elements.get(id);
  };

  const document = {
    body: el("body", "body"),
    documentElement: el("html", "html"),
    getElementById: (id) => el(id),
    querySelector: (sel) => el(`doc::${sel}`),
    querySelectorAll: () => [],
    createElement: (tag) => new El("", tag),
    createDocumentFragment: () => new El("", "fragment"),
    addEventListener() {},
    removeEventListener() {},
  };

  const storage = new Map();
  const sandbox = {
    document,
    console,
    Map,
    Set,
    JSON,
    Math,
    Date,
    Number,
    String,
    Boolean,
    Array,
    Object,
    RegExp,
    Error,
    Promise,
    Intl,
    URLSearchParams: globalThis.URLSearchParams,
    URL: globalThis.URL,
    FormData: globalThis.FormData,
    Blob: globalThis.Blob,
    crypto: globalThis.crypto,
    setTimeout: () => 0,
    clearTimeout: () => {},
    setInterval: () => 0,
    clearInterval: () => {},
    requestAnimationFrame: () => 0,
    getComputedStyle: () => ({ getPropertyValue: () => "" }),
    MutationObserver: class {
      constructor() {}
      observe() {}
      disconnect() {}
    },
    localStorage: {
      getItem: (key) => (storage.has(key) ? storage.get(key) : null),
      setItem: (key, value) => storage.set(key, String(value)),
      removeItem: (key) => storage.delete(key),
    },
    navigator: { clipboard: { writeText: async () => {} } },
    addEventListener() {},
    removeEventListener() {},
    confirm: () => true,
    alert: () => {},
    prompt: () => null,
    location: { hash: "#/workbench", replace() {}, assign() {}, reload() {} },
    history: { replaceState() {}, pushState() {} },
    fetch: async (url, opts) => {
      const method = (opts && opts.method) || "GET";
      if (method !== "GET") throw new Error(`渲染阶段不应写数据：${method} ${url}`);
      const target = String(url);
      let key = null;
      for (const candidate of Object.keys(fixtures)) {
        if (target.startsWith(candidate) && (key === null || candidate.length > key.length)) key = candidate;
      }
      if (key === null) throw new Error(`没有 fixture：${target}`);
      const body = fixtures[key];
      return {
        ok: true,
        status: 200,
        statusText: "OK",
        text: async () => JSON.stringify(body),
      };
    },
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  sandbox.self = sandbox;
  return { sandbox, writes };
}

async function main() {
  const html = fs.readFileSync(ADMIN, "utf8");
  const fixtures = JSON.parse(fs.readFileSync(FIXTURES, "utf8"));
  const script = extractScript(html);
  const { sandbox, writes } = buildSandbox(fixtures);
  const context = vm.createContext(sandbox);
  vm.runInContext(script, context, { filename: "admin.html", timeout: 20000 });

  // 脚本末尾自己调了一次 route()：等它跑完，再逐页驱动
  await new Promise((resolve) => setImmediate(resolve));
  writes.clear();

  const snapshots = {};
  const problems = [];
  const sandboxErrors = {};
  for (const route of ROUTES) {
    sandbox.location.hash = route;
    writes.clear();
    try {
      await context.route();
    } catch (error) {
      sandboxErrors[route] = (error && error.stack ? error.stack : String(error)).split("\n").slice(0, 4).join("\n    ");
      problems.push(`${route}: route() 抛出 ${error.message}`);
      continue;
    }
    const view = writes.get("view") ?? "";
    if (!view) {
      problems.push(`${route}: 没有渲染 #view`);
      continue;
    }
    if (view.includes("加载失败") || view.includes("页面脚本异常")) {
      problems.push(`${route}: 渲染进了错误分支 -> ${view.slice(0, 300)}`);
      continue;
    }
    snapshots[route] = normalize(view);
  }

  for (const [route, error] of Object.entries(sandboxErrors)) {
    problems.push(`${route}: ${error}`);
  }

  if (problems.length) {
    console.error("渲染有问题：");
    for (const problem of problems) console.error("  - " + problem);
    process.exit(1);
  }

  if (write) {
    fs.mkdirSync(path.dirname(BASELINE), { recursive: true });
    fs.writeFileSync(BASELINE, JSON.stringify(snapshots, null, 1) + "\n", "utf8");
    console.log(`baseline written: ${ROUTES.length} routes -> ${path.relative(ROOT, BASELINE)}`);
    return;
  }

  if (dump) {
    // 给 scripts/web_preview.mjs 用：把逐页渲染结果吐出来，拼成一张能直接打开的样张
    console.log(JSON.stringify(snapshots));
    return;
  }

  if (!fs.existsSync(BASELINE)) {
    console.error(`缺少基线 ${path.relative(ROOT, BASELINE)}；先跑 --write`);
    process.exit(1);
  }
  const baseline = JSON.parse(fs.readFileSync(BASELINE, "utf8"));
  const diffs = [];
  for (const route of ROUTES) {
    if (!(route in baseline)) {
      diffs.push(`${route}: 基线里没有（新增页面？跑 --write）`);
      continue;
    }
    if (baseline[route] !== snapshots[route]) {
      const index = firstDiff(baseline[route], snapshots[route]);
      diffs.push(`${route}: 输出变了，首个差异在 ${index}\n    基线: ${baseline[route].slice(Math.max(0, index - 60), index + 120)}\n    现在: ${snapshots[route].slice(Math.max(0, index - 60), index + 120)}`);
    }
  }
  for (const route of Object.keys(baseline)) {
    if (!ROUTES.includes(route)) diffs.push(`${route}: 基线里有但路由表没有（跑 --write 清理）`);
  }
  if (diffs.length) {
    console.error(`快照不一致（${diffs.length}/${ROUTES.length}）：`);
    for (const diff of diffs) console.error("  - " + diff);
    process.exit(1);
  }
  console.log(`PASS ${ROUTES.length} routes 逐字节一致`);
}

function firstDiff(a, b) {
  const limit = Math.min(a.length, b.length);
  for (let i = 0; i < limit; i++) if (a[i] !== b[i]) return i;
  return limit;
}

await main();
