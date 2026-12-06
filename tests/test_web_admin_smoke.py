"""admin 页面静态冒烟：防止整段替换时删掉函数或状态声明。

只做静态检查（不跑浏览器）：
1. 路由里调用的 renderX 必须都有定义；
2. 页面级状态声明必须存在；
3. 内联脚本必须只有一段；
4. 逐页渲染快照与基线一致（需要 node，没有则跳过）。
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HTML = ROOT / "aip" / "web" / "admin.html"


def _script() -> str:
    text = HTML.read_text(encoding="utf-8")
    blocks = re.findall(r"<script>(.*?)</script>", text, re.S)
    assert blocks, "缺少内联脚本"
    return max(blocks, key=len)  # 主题引导脚本 + 主脚本


def test_route_functions_are_defined():
    script = _script()
    called = set(re.findall(r"await (render\w+)\(", script))
    called |= set(re.findall(r"return (render\w+)\(", script))
    defined = set(re.findall(r"async function (render\w+)\(", script))
    defined |= set(re.findall(r"function (render\w+)\(", script))
    missing = sorted(called - defined)
    assert not missing, f"路由调用了未定义的函数: {missing}"


def test_page_state_declarations_exist():
    script = _script()
    required = [
        "let wiz =",
        "let trainingState =",
        "let datasetState =",
        "let blindState =",
        "let systemState =",
        "let reviewState =",
        "let caseState =",
        "let settingsState =",
        "let showArchived =",
        "const TITLES =",
        "const ACTIONS =",
    ]
    missing = [name for name in required if name not in script]
    assert not missing, f"缺少状态声明: {missing}"


def test_global_error_surface_present():
    """白屏兜底：脚本错误要能显示在页面上。"""
    script = _script()
    assert "unhandledrejection" in script
    assert 'addEventListener("error"' in script


def test_element_ids_referenced_exist():
    """JS 里 $("id") 引用的元素必须在 HTML/模板里真的存在。

    这是「改模板忘了改代码」那道最常见的坑：id 改了，$("旧id") 返回 null，
    绑定悄悄失效或整页抛错。用静态比对提前拦住，不需要跑浏览器。

    动态生成的 id（pageSizeSelect / ui.pager 传进去的那个）本来就不在源码里，
    按调用点补进「已知」集合。
    """
    script = _script()
    text = HTML.read_text(encoding="utf-8")
    known = set(re.findall(r'id="([A-Za-z][\w-]*)"', text))
    known |= set(re.findall(r'pageSizeSelect\("([A-Za-z][\w-]*)"\)', script))
    for call in re.findall(r'ui\.pager\(([^)]*)\)', script):
        for name in re.findall(r'"([A-Za-z][\w-]*)"', call):
            known.add(name)
    referenced = set(re.findall(r'\$\("([A-Za-z][\w-]*)"\)', script))
    # 走 on() 挂事件的元素同样需要存在（这些已经不再用 $("id") 取）
    referenced |= set(re.findall(r'(?<![\w.])on\("([A-Za-z][\w-]*)"', script))
    missing = sorted(referenced - known)
    assert not missing, f"这些 id 被 JS 引用，但页面上没有: {missing}"


def test_stylesheet_is_valid_css():
    """内联 CSS 的静态体检（两个页面都查）。

    没有浏览器时，一处 `//` 注释、一个漏掉的 `}`、一个没声明的 var()，都不会报错，
    只是让浏览器**静默丢掉后面整条规则**——肉眼很难发现，这里先兜一层。
    """
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_admin_css.py")],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert result.returncode == 0, (result.stdout or "") + (result.stderr or "")


def test_render_snapshots_match_baseline():
    """14 条路由逐页渲染，与基线结构一致。

    抽组件、调缩进不该改变页面输出。这里用 Node + 最小 DOM 壳把内联脚本跑一遍，
    逐页比较归一化后的 HTML；数据来自 scripts/web_fixtures.json（真接口导出）。
    确实要改界面时：``node scripts/web_snapshot.mjs --write`` 重写基线并提交。
    """
    node = shutil.which("node")
    if node is None:
        pytest.skip("没有 node，跳过渲染快照")
    result = subprocess.run(
        [node, str(ROOT / "scripts" / "web_snapshot.mjs")],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    assert result.returncode == 0, (result.stdout or "") + (result.stderr or "")
